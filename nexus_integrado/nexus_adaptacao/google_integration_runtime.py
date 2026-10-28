"""OAuth host for the existing test webhook. No credentials or grants in code.

Missing configuration stays unavailable. Enabling requires an exact server-owned
operator/clinic/calendar/Google-sub binding, independently provisioned schemas,
and persistent encryption/index keys in Render secrets. Public input cannot
supply a binding or enrollment. This host never writes Calendar events.
"""
from datetime import datetime, timedelta, timezone
import base64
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
from .google_operator_login import GoogleOperatorLogin, GoogleLoginIdentityVerifier, SupervisedFirstAdmin
from .google_operator_login_http import GoogleOperatorLoginHTTP
from .google_operator_login_pg import PostgresOperatorLoginStore

from .google_write_enrollment_http import WRITE_ENROLLMENT_ROUTES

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
    __slots__ = ('connect', 'cipher', 'index_key', 'clock')

    def __init__(self, connect, cipher, index_key, clock):
        self.connect, self.cipher, self.index_key, self.clock = connect, cipher, index_key, clock

    def __repr__(self):
        return 'StorageDependencies(<redacted>)'


def build_storage_dependencies(env, *, connect=None):
    """Pure construction from existing names; no connection or provisioning.

    Public reuse of the original OAuth host's key provider, TLS and timeouts.
    Stable key values and the key ID are unchanged. Missing dependencies fail.
    """
    key = base64.b64decode(env['NEXUS_GOOGLE_ENCRYPTION_KEY_B64'], validate=True)
    index_key = base64.b64decode(env['NEXUS_GOOGLE_INDEX_KEY_B64'], validate=True)
    if len(key) != 32 or len(index_key) != 32 or key == index_key:
        raise ValueError('Independent stable keys required')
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
                  connect=None, flow_factory=bounded_flow, bootstrap=None):
    """Compose the existing reviewed boundaries; no schema/bootstrap mutation.

    A trusted host may inject an existing supervised first-admin approval.
    This does not provision it: the repository must still verify and consume
    the matching durable approval at login completion. No request/env field
    creates an approval or turns an email into a Google subject. After confirmed
    enrollment, restart the trusted host without bootstrap for normal logins.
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
    if bootstrap is not None:
        if (type(bootstrap) is not SupervisedFirstAdmin
                or type(now) is not datetime or now.tzinfo is None or now.utcoffset() is None
                or now >= bootstrap.expires_at
                or (bootstrap.operator_id, bootstrap.clinic_id, bootstrap.calendar_id,
                    bootstrap.expected_subject) not in allowlist):
            raise ValueError('Supervised login approval unavailable')
    storage_dependencies = build_storage_dependencies(env, connect=connect)
    connect, cipher, index_key, clock = (storage_dependencies.connect, storage_dependencies.cipher,
        storage_dependencies.index_key, storage_dependencies.clock)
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
        bootstrap=bootstrap, clock=clock, enabled=True)
    return oauth, login


class GoogleIntegrationRuntime:
    def __init__(self, env, *, cert_fetch=fetch_google_certificates, builder=build_runtime,
                 bootstrap=None):
        # Explicit host injection only. The default application remains inert;
        # public requests and environment values never choose an administrator.
        if bootstrap is not None and type(bootstrap) is not SupervisedFirstAdmin:
            raise ValueError('Supervised login approval unavailable')
        self.env, self.cert_fetch, self.builder = env, cert_fetch, builder
        self._bootstrap = bootstrap
        self._lock = Lock()
        self._apps = None
        self._expires = None
        self._write_runtime = None

    def __call__(self, environ, start_response):
        path = environ.get('PATH_INFO')
        if path in WRITE_ENROLLMENT_ROUTES:
            # Independent default-off gate; no READ/login configuration prerequisite.
            # Lazy construction avoids a cycle through shared transport helpers.
            if self._write_runtime is None:
                from .google_write_enrollment_runtime import GoogleWriteEnrollmentRuntime
                self._write_runtime = GoogleWriteEnrollmentRuntime(self.env, cert_fetch=self.cert_fetch)
            return self._write_runtime(environ, start_response)
        if path not in ROUTES:
            return _response(start_response, '404 Not Found', {'error': 'not_found'})
        if environ.get('REQUEST_METHOD') != ROUTES[path]:
            return _response(start_response, '405 Method Not Allowed',
                {'error': 'method_not_allowed'}, [('Allow', ROUTES[path])])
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
                    bootstrap_args = {} if self._bootstrap is None else {'bootstrap': self._bootstrap}
                    apps = self.builder(self.env, now=now, certificates=certificates,
                        certificates_valid_until=expires, **bootstrap_args)
                    self._apps, self._expires = apps, expires
                oauth, login = self._apps
            return (login if path.startswith('/operator/') else oauth)(environ, start_response)
        except Exception:
            return _response(start_response, '503 Service Unavailable', {
                'error': 'oauth_host_unavailable', 'google_connected': False,
                'production_ready': False})


application = GoogleIntegrationRuntime(os.environ)


def audit_configuration(env):
    logging.getLogger('nexus.google.runtime').warning('NEXUS_GOOGLE_RUNTIME %s',
        json.dumps(configuration_status(env), sort_keys=True))
