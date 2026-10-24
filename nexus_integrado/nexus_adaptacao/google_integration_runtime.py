"""OAuth host for the existing test webhook. No credentials or grants in code.

Missing configuration stays unavailable. Enabling requires an exact server-owned
operator/clinic/calendar/Google-sub binding, independently provisioned schemas,
and persistent encryption/index keys in Render secrets. Public input cannot
supply a binding or enrollment. This host never writes Calendar events.
"""
from datetime import datetime, timedelta, timezone
import base64
import http.client
import json
import logging
import os
import re
from threading import Lock
from urllib.parse import urlsplit
import urllib.request

from .google_oauth_backend_http import GoogleOAuthBackend, _response
from .google_oauth_identity import GoogleIdentityVerifier
from .google_oauth_official_exchange import GoogleWebClientSecret
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from .google_oauth_pg_storage import EnvelopeCipher, PostgresOAuthStorage
from .google_oauth_readonly_preflight import GoogleOAuthReadOnlyPreflight
from .google_operator_login import GoogleOperatorLogin, GoogleLoginIdentityVerifier
from .google_operator_login_http import GoogleOperatorLoginHTTP
from .google_operator_login_pg import PostgresOperatorLoginStore
from .google_operator_identification_pg import PostgresOperatorIdentificationStore
from .google_operator_ceremony import CeremonyApplication, ROUTES as CEREMONY_ROUTES
from .google_calendar_handoff import CalendarHandoff, ROUTES as CALENDAR_HANDOFF_ROUTES
from .google_write_enrollment_http import WRITE_ENROLLMENT_ROUTES
from .google_operator_identification_http import BROWSER_COOKIE
from .google_operator_login_http import _cookies

# Optional supervised identification composition; never ambiently activated.
from .google_operator_identification import GoogleOperatorIdentification
from .google_operator_identification_http import GoogleOperatorIdentificationHTTP
from .google_operator_candidate_pg import PostgresIdentificationCandidateIntake
from .google_operator_login import _digest as _login_digest

IDENTIFICATION_ROUTES = frozenset(('/operator/identify', '/operator/identify/start',
                                   '/operator/identify/callback'))

ROUTES = {
    '/oauth/google/status': 'GET', '/oauth/google/start': 'POST',
    '/oauth/google/callback': 'GET', '/operator/login': 'GET',
    '/operator/login/start': 'POST', '/operator/login/callback': 'GET',
}
_REQUIRED = ('NEXUS_GOOGLE_CLIENT_ID', 'NEXUS_GOOGLE_CLIENT_SECRET',
    'NEXUS_GOOGLE_ORIGIN', 'NEXUS_GOOGLE_BINDINGS_JSON',
    'NEXUS_GOOGLE_ENCRYPTION_KEY_B64', 'NEXUS_GOOGLE_INDEX_KEY_B64',
    'NEXUS_META_POSTGRES_DSN')


def configuration_status(env):
    # Presence only, never values, fragments, cookies or callback parameters.
    return {'oauth_routes_published': True,
        'enabled': env.get('NEXUS_GOOGLE_OAUTH_ENABLED') == '1',
        'missing_settings': [key for key in _REQUIRED if not env.get(key)],
        'google_connected': False}


class _KeyProvider:
    def __init__(self, key): self.key = key
    def active(self): return 'render-v1', self.key
    def get(self, key_id):
        if key_id != 'render-v1': raise ValueError('Unknown key')
        return self.key


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl): return None


def fetch_google_certificates(now):
    request = urllib.request.Request('https://www.googleapis.com/oauth2/v1/certs',
                                    headers={'Accept': 'application/json'})
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=5) as response:
        if response.status != 200: raise ValueError('Certificates unavailable')
        raw = response.read(131073)
        cache = response.headers.get('Cache-Control', '')
    if len(raw) > 131072: raise ValueError('Certificates too large')
    match = re.search(r'(?:^|,)\s*max-age=(\d+)(?:,|$)', cache)
    ttl = min(300, int(match[1])) if match else 0
    if ttl < 30: raise ValueError('Certificate cache unavailable')
    certs = json.loads(raw)
    return certs, now + timedelta(seconds=ttl)


def _require_safe_oauth_diagnostics():
    """Refuse known SDK secret diagnostics without changing host settings.

    requests-oauthlib logs token request/response bodies and headers at DEBUG.
    Check inherited levels as well as explicitly configured child loggers. This
    is a point-in-time guard, not protection against concurrent reconfiguration,
    arbitrary host hooks/handlers, or other third-party diagnostic mechanisms.
    """
    prefixes = ('oauthlib', 'requests_oauthlib', 'google_auth_oauthlib')
    if (os.environ.get('SSLKEYLOGFILE')
            or http.client.HTTPConnection.debuglevel != 0
            or http.client.HTTPSConnection.debuglevel != 0):
        raise ValueError('OAuth diagnostics configuration unavailable')
    names = set(prefixes)
    names.update(name for name in tuple(logging.Logger.manager.loggerDict)
                 if any(name.startswith(prefix + '.') for prefix in prefixes))
    if any(logging.getLogger(name).isEnabledFor(logging.DEBUG) for name in names):
        raise ValueError('OAuth diagnostics configuration unavailable')


def bounded_flow(config, **kwargs):
    _require_safe_oauth_diagnostics()
    from google_auth_oauthlib.flow import Flow
    _require_safe_oauth_diagnostics()  # Include loggers registered by SDK imports.
    flow = Flow.from_client_config(config, **kwargs)
    # Keep official Flow, but never inherit requests' proxy/netrc/CA overrides.
    # Host diagnostics are checked separately; no process-global settings change.
    flow.oauth2session.trust_env = False
    flow.oauth2session.verify = True
    flow.oauth2session.proxies = {}
    fetch = flow.fetch_token
    def bounded_fetch(**params):
        _require_safe_oauth_diagnostics()
        params['timeout'] = 10
        params['allow_redirects'] = False
        params['verify'] = True
        params['proxies'] = {}
        return fetch(**params)
    flow.fetch_token = bounded_fetch
    return flow


def build_runtime(env, *, now, certificates, certificates_valid_until,
                  connect=None, flow_factory=bounded_flow):
    """Compose the existing reviewed boundaries; no schema/bootstrap mutation.

    The first principal must be provisioned by the supervised enrollment path.
    Merely setting these environment variables never enrolls a Google account.
    """
    status = configuration_status(env)
    if not status['enabled'] or status['missing_settings']:
        raise ValueError('OAuth configuration incomplete')
    origin = env['NEXUS_GOOGLE_ORIGIN']
    parsed = urlsplit(origin)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.path or
            parsed.query or parsed.fragment or parsed.username or parsed.password or
            parsed.port not in (None, 443) or any(ord(c) < 33 for c in origin)):
        raise ValueError('Invalid OAuth origin')
    rows = json.loads(env['NEXUS_GOOGLE_BINDINGS_JSON'])
    if type(rows) is not list or not 1 <= len(rows) <= 100:
        raise ValueError('Explicit bindings required')
    if any(type(row) is not list or len(row) != 4 or
           any(type(v) is not str or not v for v in row) for row in rows):
        raise ValueError('Invalid bindings')
    allowlist = frozenset(tuple(row) for row in rows)
    key = base64.b64decode(env['NEXUS_GOOGLE_ENCRYPTION_KEY_B64'], validate=True)
    index_key = base64.b64decode(env['NEXUS_GOOGLE_INDEX_KEY_B64'], validate=True)
    if len(key) != 32 or len(index_key) != 32 or key == index_key:
        raise ValueError('Independent stable keys required')
    dsn = env['NEXUS_META_POSTGRES_DSN']
    if not dsn.startswith(('postgresql://', 'postgres://')):
        raise ValueError('Postgres required')
    if connect is None:
        import psycopg
        def connect():
            return psycopg.connect(dsn, sslmode='require', connect_timeout=5,
                options='-c statement_timeout=5000 -c lock_timeout=2000',
                autocommit=False)
    clock = lambda: datetime.now(timezone.utc)
    cipher = EnvelopeCipher(_KeyProvider(key))
    operator_store = PostgresOperatorLoginStore(connect, cipher, index_key=index_key)
    storage = PostgresOAuthStorage(connect, cipher, clock=clock,
        index_key=index_key, identity_profile_enabled=True)
    client_id, secret = env['NEXUS_GOOGLE_CLIENT_ID'], env['NEXUS_GOOGLE_CLIENT_SECRET']
    calendars = {}
    for operator, clinic, calendar, subject in allowlist:
        calendars.setdefault(clinic, set()).add(calendar)
    calendars = {clinic: tuple(sorted(values)) for clinic, values in calendars.items()}
    client = GoogleWebClientSecret(client_id, secret, origin + '/oauth/google/callback')
    verifier = GoogleIdentityVerifier(client_id=client_id, certificates=certificates,
        certificates_valid_until=certificates_valid_until, allowlist=allowlist)
    resolver = GoogleOAuthOperatorSessionResolver(origin=origin,
        load_session_by_digest=operator_store.load_session_by_digest, clock=clock)
    preflight = GoogleOAuthReadOnlyPreflight(client_id=client_id,
        redirect_uri=client.redirect_uri, allowed_calendars_by_clinic=calendars,
        state_store=storage, identity_profile_enabled=True)
    oauth = GoogleOAuthBackend(preflight=preflight, client=client,
        resolve_operator=resolver, identity_verifier=verifier,
        identity_profile_enabled=True, vault=storage, intents=storage,
        flow_factory=flow_factory, exchange_enabled=True, clock=clock)
    login_client = GoogleWebClientSecret(client_id, secret, origin + '/operator/login/callback')
    login_verifier = GoogleLoginIdentityVerifier(client_id=client_id,
        certificates=certificates, certificates_valid_until=certificates_valid_until)
    login_core = GoogleOperatorLogin(client=login_client, verifier=login_verifier,
        repository=operator_store, flow_factory=flow_factory, clock=clock, enabled=True)
    login = GoogleOperatorLoginHTTP(core=login_core, browser_store=operator_store,
        clock=clock, enabled=True)
    return oauth, login


def build_calendar_reader(env, *, enabled=False, connect=None, page_loader=None,
                          clock=lambda: datetime.now(timezone.utc)):
    """Explicit, default-off private factory; no public route or readiness claim.

    Two independent host gates must opt in. Neither gate grants read authority:
    every read still requires a current session, exact configured binding and a
    separately provisioned current DB policy with consent/read permission. OAuth
    link permission alone is insufficient. Construction performs no I/O, policy
    provisioning, token refresh or provider calls. Runtime calls this factory
    only for independently gated first-party read preparation/verification paths;
    deployment/schema/consent approval remain separate requirements.

    The default provider adapter is the existing bounded GET-only transport.
    The host connection factory must return fresh exclusive transactions with
    SELECT-only policy access; no admin role or schema ownership is appropriate.
    """
    try:
        if (enabled is not True or type(enabled) is not bool
                or env.get('NEXUS_GOOGLE_CALENDAR_READ_ENABLED') != '1'):
            raise ValueError()
        required = ('NEXUS_GOOGLE_ORIGIN', 'NEXUS_GOOGLE_BINDINGS_JSON',
                    'NEXUS_GOOGLE_ENCRYPTION_KEY_B64', 'NEXUS_GOOGLE_INDEX_KEY_B64',
                    'NEXUS_META_POSTGRES_DSN')
        if any(type(env.get(name)) is not str or not env[name] for name in required):
            raise ValueError()
        rows = json.loads(env['NEXUS_GOOGLE_BINDINGS_JSON'])
        if (type(rows) is not list or not 1 <= len(rows) <= 100
                or any(type(row) is not list or len(row) != 4 or
                    any(type(value) is not str or not 1 <= len(value) <= 512
                        or any(ord(c) < 33 or ord(c) == 127 for c in value)
                        for value in row) for row in rows)):
            raise ValueError()
        allowlist = frozenset(tuple(row) for row in rows)
        if len(allowlist) != len(rows):
            raise ValueError()
        key = base64.b64decode(env['NEXUS_GOOGLE_ENCRYPTION_KEY_B64'], validate=True)
        index_key = base64.b64decode(env['NEXUS_GOOGLE_INDEX_KEY_B64'], validate=True)
        if len(key) != 32 or len(index_key) != 32 or key == index_key:
            raise ValueError()
        dsn = env['NEXUS_META_POSTGRES_DSN']
        if not dsn.startswith(('postgresql://', 'postgres://')):
            raise ValueError()
        if connect is None:
            def connect():
                import psycopg
                return psycopg.connect(dsn, sslmode='require', connect_timeout=5,
                    options='-c statement_timeout=5000 -c lock_timeout=2000',
                    autocommit=False)
        if not callable(connect) or not callable(clock):
            raise ValueError()
        from .google_calendar_read_policy_pg import PostgresCalendarReadPolicyRepository
        from .google_operator_calendar_reader import GoogleOperatorCalendarReader
        from .google_readonly import _http_get_json
        cipher = EnvelopeCipher(_KeyProvider(key))
        sessions = PostgresOperatorLoginStore(connect, cipher, index_key=index_key)
        resolver = GoogleOAuthOperatorSessionResolver(origin=env['NEXUS_GOOGLE_ORIGIN'],
            load_session_by_digest=sessions.load_session_by_digest, clock=clock)
        vault = PostgresOAuthStorage(connect, cipher, clock=clock, index_key=index_key,
                                    identity_profile_enabled=True)
        policies = PostgresCalendarReadPolicyRepository(connect, cipher,
            clock=clock, index_key=index_key)
        def load_policy(context):
            if (context.operator_id, context.clinic_id, context.calendar_id,
                    context.expected_google_account) not in allowlist:
                raise PermissionError('Current Calendar binding required')
            return policies.load_read_policy(context)
        return GoogleOperatorCalendarReader(resolve_operator=resolver,
            load_read_policy=load_policy, load_credential=vault.load_read_credential,
            page_loader=_http_get_json if page_loader is None else page_loader,
            clock=clock, enabled=True)
    except Exception:
        raise ValueError('Calendar reader configuration unavailable') from None


def build_identification_application(*, client, verifier, identification_store,
        browser_store, supervisor_challenge, browser_digest, clock,
        flow_factory=bounded_flow, enabled=False):
    """Compose existing reviewed parts for ONE pre-provisioned ceremony.

    No env reader, provisioning, cookie delivery, DDL or grant. The same clock,
    challenge and identification store are shared by core and private intake.
    Browser digest is server-supplied provisioning context, never request JSON.
    Missing dependencies raise before any connection; default is disabled.
    """
    digest = _login_digest(b'identification-supervisor', supervisor_challenge)
    intake = PostgresIdentificationCandidateIntake(
        identification_store=identification_store, challenge_digest=digest,
        browser_digest=browser_digest, clock=clock)
    core = GoogleOperatorIdentification(client=client, verifier=verifier,
        store=identification_store, flow_factory=flow_factory, clock=clock,
        enabled=enabled)
    return GoogleOperatorIdentificationHTTP(core=core, browser_store=browser_store,
        supervisor_challenge=supervisor_challenge, candidate_sink=intake,
        clock=clock, enabled=enabled)


def build_ceremony(env, *, cert_fetch=fetch_google_certificates, connect=None,
                   flow_factory=bounded_flow, clock=lambda:datetime.now(timezone.utc)):
    """Opt-in restricted-runtime composition, independent of Calendar bindings.

    No private adapter/admin connection imported here. Missing config fails closed.
    Administrative provisioning remains an explicit terminal-only operation.
    """
    if env.get('NEXUS_GOOGLE_ENROLLMENT_ENABLED')!='1':raise ValueError('Ceremony disabled')
    origin=env['NEXUS_GOOGLE_ORIGIN']
    key=base64.b64decode(env['NEXUS_GOOGLE_ENCRYPTION_KEY_B64'],validate=True)
    index=base64.b64decode(env['NEXUS_GOOGLE_INDEX_KEY_B64'],validate=True)
    if len(key)!=32 or len(index)!=32 or key==index:raise ValueError('Independent stable keys required')
    if connect is None:
        dsn=env['NEXUS_META_POSTGRES_DSN']
        if not dsn.startswith(('postgresql://','postgres://')):raise ValueError('Postgres required')
        def connect():
            import psycopg
            return psycopg.connect(dsn,sslmode='require',connect_timeout=5,
                options='-c statement_timeout=5000 -c lock_timeout=2000',autocommit=False)
    cipher=EnvelopeCipher(_KeyProvider(key))
    operator_store=PostgresOperatorLoginStore(connect,cipher,index_key=index)
    identification_store=PostgresOperatorIdentificationStore(connect,cipher,index_key=index)
    client_id=env['NEXUS_GOOGLE_CLIENT_ID'];secret=env['NEXUS_GOOGLE_CLIENT_SECRET']
    def components(context):
        now=clock();certificates,expires=cert_fetch(now)
        verifier=GoogleLoginIdentityVerifier(client_id=client_id,certificates=certificates,certificates_valid_until=expires)
        identification_client=GoogleWebClientSecret(client_id,secret,origin+'/operator/identify/callback')
        identification=build_identification_application(client=identification_client,verifier=verifier,
            identification_store=identification_store,browser_store=operator_store,
            supervisor_challenge=context[0],browser_digest=context[2],clock=clock,
            flow_factory=flow_factory,enabled=True)
        login_client=GoogleWebClientSecret(client_id,secret,origin+'/operator/login/callback')
        core=GoogleOperatorLogin(client=login_client,verifier=verifier,repository=operator_store,
            flow_factory=flow_factory,clock=clock,enabled=True)
        def login(approval):
            return GoogleOperatorLoginHTTP(core=core,browser_store=operator_store,bootstrap=approval,clock=clock,enabled=True)
        return identification,login,operator_store
    return CeremonyApplication(origin=origin,index_key=index,components=components,clock=clock,enabled=True)


class GoogleIntegrationRuntime:
    def __init__(self, env, *, cert_fetch=fetch_google_certificates, builder=build_runtime,
                 identification=None, calendar_reader_builder=build_calendar_reader):
        if identification is not None and (type(identification) is not GoogleOperatorIdentificationHTTP
                or (env.get('NEXUS_GOOGLE_ORIGIN') and
                    env['NEXUS_GOOGLE_ORIGIN'] != identification.origin)):
            raise ValueError('Explicit compatible identification application required')
        if not callable(calendar_reader_builder):
            raise ValueError("Explicit Calendar reader factory required")
        self.calendar_reader_builder = calendar_reader_builder
        self.identification = identification
        self.env, self.cert_fetch, self.builder = env, cert_fetch, builder
        self._lock = Lock()
        self._apps = None
        self._expires = None
        self._write_runtime = None

    def __call__(self, environ, start_response):
        # Compose buffered applications without catching server output errors.
        # Provider/storage failures remain redacted; never retry either stage.
        prepared = []
        def prepare(status, headers):
            prepared.append((status, headers))
        try:
            body = self._handle(environ, prepare)
            if len(prepared) != 1:
                raise ValueError('Invalid buffered response')
        except Exception:
            return _response(start_response, '503 Service Unavailable', {
                'error': 'oauth_host_unavailable', 'google_connected': False,
                'production_ready': False})
        start_response(*prepared[0])
        return body

    def _handle(self, environ, start_response):
        path = environ.get('PATH_INFO')
        if path in WRITE_ENROLLMENT_ROUTES:
            # Lazy import avoids the WRITE factory's shared transport/config
            # helpers creating an import cycle. Construction performs no I/O.
            if self._write_runtime is None:
                from .google_write_enrollment_runtime import GoogleWriteEnrollmentRuntime
                self._write_runtime=GoogleWriteEnrollmentRuntime(self.env,cert_fetch=self.cert_fetch)
            return self._write_runtime(environ,start_response)
        if path in CEREMONY_ROUTES or (self.env.get('NEXUS_GOOGLE_ENROLLMENT_ENABLED')=='1'
                and (path in IDENTIFICATION_ROUTES or (path.startswith('/operator/login')
                and BROWSER_COOKIE in _cookies(environ.get('HTTP_COOKIE'))))):
            if self.env.get('NEXUS_GOOGLE_ENROLLMENT_ENABLED')!='1':
                return _response(start_response,'503 Service Unavailable',{'error':'ceremony_disabled'})
            return build_ceremony(self.env,cert_fetch=self.cert_fetch)(environ,start_response)
        if path in IDENTIFICATION_ROUTES:
            # Independent of Calendar bindings: identity discovery cannot depend
            # on an already enrolled subject. Explicit injection is still required.
            if self.identification is None:
                return _response(start_response, '503 Service Unavailable', {
                    'error': 'identification_not_configured', 'operator_authenticated': False,
                    'administrator_authorized': False, 'google_connected': False,
                    'production_ready': False})
            return self.identification(environ, start_response)
        if path not in ROUTES and path not in CALENDAR_HANDOFF_ROUTES:
            return _response(start_response, '404 Not Found', {'error': 'not_found'})
        expected_method = ROUTES.get(path, CALENDAR_HANDOFF_ROUTES.get(path))
        if environ.get('REQUEST_METHOD') != expected_method:
            return _response(start_response, '405 Method Not Allowed',
                {'error': 'method_not_allowed'}, [('Allow', expected_method)])
        read_path = path in ('/operator/calendar/read-script',
                             '/operator/calendar/read-session', '/operator/calendar/verify')
        if read_path and self.env.get('NEXUS_GOOGLE_CALENDAR_READ_ENABLED') != '1':
            return _response(start_response,'503 Service Unavailable',{'error':'calendar_read_disabled'})
        status = configuration_status(self.env)
        if not status['enabled'] or status['missing_settings']:
            return _response(start_response, '503 Service Unavailable', {
                'error': 'oauth_host_configuration_required',
                'oauth_routes_published': True, 'google_connected': False,
                'production_ready': False})
        try:
            # Do not fetch certificates for arbitrary hosts or HTTP traffic.
            origin = urlsplit(self.env['NEXUS_GOOGLE_ORIGIN'])
            if (environ.get('wsgi.url_scheme') != 'https' or
                    environ.get('HTTP_HOST') != origin.netloc):
                return _response(start_response, '400 Bad Request', {'error': 'invalid_origin'})
            with self._lock:
                now = datetime.now(timezone.utc)
                if self._apps is None or now >= self._expires:
                    certificates, expires = self.cert_fetch(now)
                    apps = self.builder(self.env, now=now, certificates=certificates,
                        certificates_valid_until=expires)
                    self._apps, self._expires = apps, expires
                oauth, login = self._apps
            if path in CALENDAR_HANDOFF_ROUTES or (path == '/oauth/google/callback'
                    and 'text/html' in environ.get('HTTP_ACCEPT', '').split(',')):
                reader = None
                if self.env.get('NEXUS_GOOGLE_CALENDAR_READ_ENABLED') == '1' and (
                        path == '/operator/calendar' or read_path):
                    try:
                        reader = self.calendar_reader_builder(self.env, enabled=True)
                    except Exception:
                        if read_path:
                            return _response(start_response,'503 Service Unavailable',
                                {'error':'calendar_read_configuration_required'})
                return CalendarHandoff(oauth, reader=reader)(environ, start_response)
            return (login if path.startswith('/operator/') else oauth)(environ, start_response)
        except Exception:
            return _response(start_response, '503 Service Unavailable', {
                'error': 'oauth_host_unavailable', 'google_connected': False,
                'production_ready': False})


application = GoogleIntegrationRuntime(os.environ)


def audit_configuration(env):
    logging.getLogger('nexus.google.runtime').warning('NEXUS_GOOGLE_RUNTIME %s',
        json.dumps(configuration_status(env), sort_keys=True))
