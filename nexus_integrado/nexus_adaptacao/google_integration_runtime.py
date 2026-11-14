"""OAuth host for the existing test webhook. No credentials or grants in code.

Missing configuration stays unavailable. Enabling requires an exact server-owned
operator/clinic/calendar/Google-sub binding, independently provisioned schemas,
and persistent encryption/index keys in Render secrets. Public input cannot
supply a binding or enrollment. This host never writes Calendar events.
"""
from datetime import datetime, timedelta, timezone
import base64
import hashlib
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

from .google_write_enrollment_http import WRITE_ENROLLMENT_ROUTES
from .google_service_config_approval_ui import CONFIG_APPROVAL_ROUTES

from .google_operator_identification_pg import PostgresOperatorIdentificationStore
from .google_operator_ceremony import CeremonyApplication, ROUTES as CEREMONY_ROUTES
from .google_read_consent_ui import ReadConsentUI, READ_UI_ROUTES
from .google_operator_login_ui import NormalLoginUI, LOGIN_UI_ROUTES
from .google_operator_identification_http import BROWSER_COOKIE
from .google_operator_login_http import _cookies
from .google_operator_identification import GoogleOperatorIdentification
from .google_operator_identification_http import GoogleOperatorIdentificationHTTP
from .google_operator_candidate_pg import PostgresIdentificationCandidateIntake
from .google_operator_login import _digest as _login_digest

PILOT_PROFILE_SETTING = 'NEXUS_OPERATOR_PILOT_PROFILE'

def pilot_session_seconds(env):
    profile = env.get(PILOT_PROFILE_SETTING)
    if profile is None or profile == '': return None
    if profile == 'twenty-four-hour-v1':
        # Server configuration only, restricted to the current test services.
        if env.get('NEXUS_GOOGLE_ORIGIN') not in (
                'https://nexus-agenda-login-teste.onrender.com',
                'https://nexus-whatsapp-entrada-teste.onrender.com'):
            raise ValueError('24-hour authorization requires the fixed test origin')
        return 86400  # Absolute lifetime; never sliding or an automatic pilot START.
    if profile != 'two-hour-v1': raise ValueError('Invalid finite pilot profile')
    return 8100  # 2h window plus at most 15min authenticated preparation; no renewal.


IDENTIFICATION_ROUTES = frozenset(('/operator/identify', '/operator/identify/start',
                                   '/operator/identify/callback'))


ROUTES = {
    '/oauth/google/status': 'GET', '/oauth/google/start': 'POST',
    '/oauth/google/callback': 'GET', '/operator/login': 'GET',
    '/operator/login/start': 'POST', '/operator/login/callback': 'GET',
}
# Existing WSGI dispatches membership in ROUTES; no shared-host edits needed.
# Ceremony method/origin/CSRF enforcement remains inside its reviewed application.
ROUTES.update({path: ('POST' if path.endswith(('-start', '/reset')) else 'GET')
               for path in CEREMONY_ROUTES})
ROUTES.update(READ_UI_ROUTES)
ROUTES.update(LOGIN_UI_ROUTES)
ROUTES.update(CONFIG_APPROVAL_ROUTES)
ROUTES.update({'/operator/identify':'GET', '/operator/identify/start':'POST',
               '/operator/identify/callback':'GET'})
_REQUIRED = ('NEXUS_GOOGLE_CLIENT_ID', 'NEXUS_GOOGLE_CLIENT_SECRET',
    'NEXUS_GOOGLE_ORIGIN', 'NEXUS_GOOGLE_BINDINGS_JSON',
    'NEXUS_GOOGLE_ENCRYPTION_KEY_B64', 'NEXUS_GOOGLE_INDEX_KEY_B64',
    'NEXUS_META_POSTGRES_DSN')


def configuration_status(env, *, dsn_setting="NEXUS_META_POSTGRES_DSN"):
    required = tuple(dsn_setting if k == "NEXUS_META_POSTGRES_DSN" else k for k in _REQUIRED)
    # Presence only, never values, fragments, cookies or callback parameters.
    return {'oauth_routes_published': True,
        'enabled': env.get('NEXUS_GOOGLE_OAUTH_ENABLED') == '1',
        'missing_settings': [key for key in required if not env.get(key)],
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


def bounded_flow(config, **kwargs):
    from google_auth_oauthlib.flow import Flow
    flow = Flow.from_client_config(config, **kwargs)
    fetch = flow.fetch_token
    def bounded_fetch(**params):
        params['timeout'] = 10
        params['allow_redirects'] = False
        return fetch(**params)
    flow.fetch_token = bounded_fetch
    return flow


class StorageDependencies:
    """Existing connection/cipher/index custody; never serialize or log values."""
    __slots__ = ('connect', 'cipher', 'index_key', 'clock', '_vault')

    def __init__(self, connect, cipher, index_key, clock):
        self.connect, self.cipher, self.index_key, self.clock = connect, cipher, index_key, clock
        self._vault = PostgresOAuthStorage(connect, cipher, clock=clock,
            index_key=index_key, identity_profile_enabled=True)

    def oauth_vault(self):
        return self._vault

    def __repr__(self):
        return 'StorageDependencies(<redacted>)'


def build_storage_dependencies(env, *, connect=None, dsn=None):
    """Pure construction from existing names; no connection or provisioning.

    Public reuse of the original OAuth host's key provider, TLS and timeouts.
    Stable key values and the key ID are unchanged. Missing dependencies fail.
    """
    key = base64.b64decode(env['NEXUS_GOOGLE_ENCRYPTION_KEY_B64'], validate=True)
    index_key = base64.b64decode(env['NEXUS_GOOGLE_INDEX_KEY_B64'], validate=True)
    if len(key) != 32 or len(index_key) != 32 or key == index_key:
        raise ValueError('Independent stable keys required')
    # Explicit enrollment custody must not read the legacy Meta/default DSN.
    if dsn is None:
        dsn = env['NEXUS_META_POSTGRES_DSN']
    if not dsn.startswith(('postgresql://', 'postgres://')):
        raise ValueError('Postgres required')
    if connect is None:
        from .google_service_scram_pg import connect_service
        def connect():
            return connect_service(dsn, sslmode='require', connect_timeout=5,
                options='-c statement_timeout=5000 -c lock_timeout=2000',
                autocommit=False)
    clock = lambda: datetime.now(timezone.utc)
    cipher = EnvelopeCipher(_KeyProvider(key))
    return StorageDependencies(connect, cipher, index_key, clock)


def build_runtime(env, *, now, certificates, certificates_valid_until,
                  connect=None, flow_factory=bounded_flow, dsn_setting="NEXUS_META_POSTGRES_DSN",
                  storage_dependencies=None):
    """Compose the existing reviewed boundaries; no schema/bootstrap mutation.

    The first principal must be provisioned by the supervised enrollment path.
    Merely setting these environment variables never enrolls a Google account.
    """
    status = configuration_status(env, dsn_setting=dsn_setting)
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
    if storage_dependencies is None:
        storage_dependencies = build_storage_dependencies(env, connect=connect, dsn=env[dsn_setting])
    elif type(storage_dependencies) is not StorageDependencies or connect is not None:
        raise ValueError('Explicit stable storage dependencies required')
    connect, cipher, index_key, clock = (storage_dependencies.connect, storage_dependencies.cipher,
        storage_dependencies.index_key, storage_dependencies.clock)
    operator_store = PostgresOperatorLoginStore(connect, cipher, index_key=index_key)
    # The READ refresher and every rebuilt reader must share this exact vault.
    storage = storage_dependencies.oauth_vault()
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
        repository=operator_store, flow_factory=flow_factory, clock=clock, enabled=True,
        app_session_seconds=pilot_session_seconds(env))
    login = GoogleOperatorLoginHTTP(core=login_core, browser_store=operator_store,
        clock=clock, enabled=True)
    return oauth, login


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
    # Parse exactly as the SCRAM connector does, including URI user overrides.
    # No fallback: the private approval CLI and legacy Meta custody stay separate.
    try:
        from psycopg.conninfo import conninfo_to_dict
        dsn = env.get('NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN')
        if (type(dsn) is not str or not dsn.startswith(('postgresql://', 'postgres://'))
                or conninfo_to_dict(dsn).get('user') != 'nexus_pilot_runtime_v1'):
            raise ValueError()
    except Exception:
        raise ValueError('Enrollment runtime DSN required') from None
    origin=env['NEXUS_GOOGLE_ORIGIN']
    dependencies = build_storage_dependencies(env, connect=connect, dsn=dsn)
    operator_store = PostgresOperatorLoginStore(dependencies.connect,
        dependencies.cipher, index_key=dependencies.index_key)
    identification_store = PostgresOperatorIdentificationStore(dependencies.connect,
        dependencies.cipher, index_key=dependencies.index_key)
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
            flow_factory=flow_factory,clock=clock,enabled=True,
            app_session_seconds=pilot_session_seconds(env))
        def login(approval):
            return GoogleOperatorLoginHTTP(core=core,browser_store=operator_store,bootstrap=approval,clock=clock,enabled=True)
        return identification,login,operator_store
    return CeremonyApplication(origin=origin,index_key=dependencies.index_key,components=components,clock=clock,enabled=True)


class GoogleIntegrationRuntime:
    def __init__(self, env, *, cert_fetch=fetch_google_certificates, builder=build_runtime, read_reader_factory=None, dsn_setting="NEXUS_META_POSTGRES_DSN", write_connect=None, config_approval_factory=None, manual_read_check=True):
        if read_reader_factory is not None and not callable(read_reader_factory):
            raise ValueError('Explicit READ reader factory required')
        self.env, self.cert_fetch, self.builder = env, cert_fetch, builder
        self._dsn_setting = dsn_setting
        self._read_reader_factory = read_reader_factory
        self._manual_read_check = manual_read_check
        self._lock = Lock()
        self._apps = None
        self._expires = None
        self._configuration_hash = None
        self._storage_dependencies = None
        self._storage_configuration_hash = None
        if write_connect is not None and not callable(write_connect): raise ValueError()
        self._write_connect = write_connect
        if config_approval_factory is not None and not callable(config_approval_factory): raise ValueError()
        self._config_approval_factory = config_approval_factory
        self._config_approval = None
        self._write_runtime = None

    def __call__(self, environ, start_response):
        # Buffer exactly once; server/output errors must never replay a claim.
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

    def backend(self, environ):
        """Return the guarded cached backend; never resolve a session from env.

        Host/origin and configuration are checked before certificate I/O. The
        returned backend remains a snapshot, not a lease across config changes.
        """
        return self._backend_apps(environ)[0]

    def _backend_apps(self, environ):
        status = configuration_status(self.env, dsn_setting=self._dsn_setting)
        if not status['enabled'] or status['missing_settings']:
            raise ValueError('OAuth configuration incomplete')
        origin = urlsplit(self.env['NEXUS_GOOGLE_ORIGIN'])
        if (environ.get('wsgi.url_scheme') != 'https' or
                environ.get('HTTP_HOST') != origin.netloc):
            raise ValueError('Invalid OAuth origin')
        def configuration_hash():
            keys = tuple(self._dsn_setting if k == 'NEXUS_META_POSTGRES_DSN' else k
                         for k in _REQUIRED) + ('NEXUS_GOOGLE_OAUTH_ENABLED', PILOT_PROFILE_SETTING)
            return hashlib.sha256(json.dumps([self.env.get(k) for k in keys],
                ensure_ascii=True, separators=(',', ':')).encode()).digest()
        with self._lock:
            now = datetime.now(timezone.utc)
            snapshot = configuration_hash()
            if self._apps is None or now >= self._expires or snapshot != self._configuration_hash:
                self._apps, self._expires, self._configuration_hash = None, None, None
                certificates, expires = self.cert_fetch(now)
                kwargs = dict(now=now, certificates=certificates, certificates_valid_until=expires)
                # Preserve existing custom builder signatures for the legacy host.
                if self._dsn_setting != 'NEXUS_META_POSTGRES_DSN':
                    kwargs['dsn_setting'] = self._dsn_setting
                if self.builder is build_runtime:
                    # Certificate expiry rebuilds identity verifiers, not storage.
                    # Configuration changes get new custody; the READ factory
                    # rejects them without discarding its uncertainty holds.
                    if self._storage_configuration_hash != snapshot:
                        dependencies = build_storage_dependencies(
                            self.env, dsn=self.env[self._dsn_setting])
                        self._storage_dependencies = dependencies
                        self._storage_configuration_hash = snapshot
                    kwargs['storage_dependencies'] = self._storage_dependencies
                apps = self.builder(self.env, **kwargs)
                if snapshot != configuration_hash():
                    raise ValueError('Configuration changed during build')
                self._apps, self._expires, self._configuration_hash = apps, expires, snapshot
            if snapshot != configuration_hash(): raise ValueError('Configuration changed')
            return self._apps

    def _handle(self, environ, start_response):
        path = environ.get('PATH_INFO')
        if (path in CEREMONY_ROUTES or path in IDENTIFICATION_ROUTES or
                (self.env.get('NEXUS_GOOGLE_ENROLLMENT_ENABLED') == '1'
                 and path in ('/operator/login', '/operator/login/start', '/operator/login/callback')
                 and BROWSER_COOKIE in _cookies(environ.get('HTTP_COOKIE')))):
            if self.env.get('NEXUS_GOOGLE_ENROLLMENT_ENABLED') != '1':
                return _response(start_response, '503 Service Unavailable',
                                 {'error': 'ceremony_disabled'})
            try:
                return build_ceremony(self.env, cert_fetch=self.cert_fetch)(environ, start_response)
            except Exception:
                return _response(start_response, '503 Service Unavailable',
                                 {'error': 'ceremony_unavailable'})
        if path in CONFIG_APPROVAL_ROUTES:
            if self._config_approval_factory is None:
                return _response(start_response, '503 Service Unavailable', {'error':'configuration_approval_disabled'})
            if self._config_approval is None:
                self._config_approval = self._config_approval_factory()
            return self._config_approval(environ, start_response)
        if path in WRITE_ENROLLMENT_ROUTES:
            # Independent default-off gate; no READ/login configuration prerequisite.
            # Lazy construction avoids a cycle through shared transport helpers.
            if self._write_runtime is None:
                from .google_write_enrollment_runtime import GoogleWriteEnrollmentRuntime
                self._write_runtime = GoogleWriteEnrollmentRuntime(self.env, cert_fetch=self.cert_fetch,
                    dsn_setting=self._dsn_setting, connect=self._write_connect)
            return self._write_runtime(environ, start_response)
        if path not in ROUTES:
            return _response(start_response, '404 Not Found', {'error': 'not_found'})
        if environ.get('REQUEST_METHOD') != ROUTES[path]:
            return _response(start_response, '405 Method Not Allowed',
                {'error': 'method_not_allowed'}, [('Allow', ROUTES[path])])
        status = configuration_status(self.env, dsn_setting=self._dsn_setting)
        if not status['enabled'] or status['missing_settings']:
            return _response(start_response, '503 Service Unavailable', {
                'error': 'oauth_host_configuration_required',
                'oauth_routes_published': True, 'google_connected': False,
                'production_ready': False})
        try:
            origin = urlsplit(self.env['NEXUS_GOOGLE_ORIGIN'])
            if (environ.get('wsgi.url_scheme') != 'https' or environ.get('HTTP_HOST') != origin.netloc):
                return _response(start_response, '400 Bad Request', {'error': 'invalid_origin'})
            oauth, login = self._backend_apps(environ)
            if path in READ_UI_ROUTES:
                return ReadConsentUI(oauth, reader_factory=self._read_reader_factory,
                                     manual_read_check=self._manual_read_check)(environ, start_response)
            if path == '/oauth/google/callback' and 'text/html' in environ.get('HTTP_ACCEPT', ''):
                return ReadConsentUI(oauth).callback(environ, start_response)
            if path == '/operator/login/renew':
                # Explicit existing-principal login, independent of a stale
                # first-enrollment browser pairing. No bootstrap is injected:
                # the reviewed core still requires an active approved principal
                # after Google verifies the OIDC identity. No enrollment/grant.
                return NormalLoginUI(login)(dict(environ, PATH_INFO='/operator/login'), start_response)
            if (path in LOGIN_UI_ROUTES or
                    path in ('/operator/login', '/operator/login/callback')
                    and 'text/html' in environ.get('HTTP_ACCEPT', '')):
                return NormalLoginUI(login)(environ, start_response)
            return (login if path.startswith('/operator/') else oauth)(environ, start_response)
        except Exception:
            return _response(start_response, '503 Service Unavailable', {
                'error': 'oauth_host_unavailable', 'google_connected': False,
                'production_ready': False})


application = GoogleIntegrationRuntime(os.environ)


def local_first_enrollment():
    """Gunicorn factory for the separate, loopback-only supervised ceremony."""
    if os.environ.get('NEXUS_GOOGLE_ORIGIN') != 'https://localhost':
        raise ValueError('Local enrollment requires the exact HTTPS origin')
    return build_ceremony(os.environ)


def audit_configuration(env):
    logging.getLogger('nexus.google.runtime').warning('NEXUS_GOOGLE_RUNTIME %s',
        json.dumps(configuration_status(env), sort_keys=True))


