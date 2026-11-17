"""Opt-in existing-operator login and separately enabled Google consent.

The V5 supervisor is never constructed. Its journal/fence is not edited.
Existing OIDC, principal approval, CSRF, cookies and session storage stay in
the reviewed Google runtime. Consent requires another default-off flag and
the core's current stored policy. No Calendar mutation or Meta route exists.
"""
import json
import os
from threading import Lock

ORIGIN = 'https://nexus-agenda-login-teste.onrender.com'
SERVICE = 'srv-dbqgsqgn74is73c5hn40'
ROUTES = {
    '/operator/login': 'GET',
    '/operator/login/renew': 'GET',
    '/operator/login/script': 'GET',
    '/operator/login/ui-start': 'POST',
    '/operator/login/start': 'POST',
    '/operator/login/callback': 'GET',
}
CONSENT_ROUTES = {
    '/oauth/google/status': 'GET',
    '/oauth/google/start': 'POST',
    '/oauth/google/callback': 'GET',
    '/operator/calendar/read': 'GET',
    '/operator/calendar/read/script': 'GET',
    '/operator/calendar/read/session': 'POST',
    '/operator/calendar/read/start': 'POST',
    '/operator/calendar/read/check': 'POST',
    '/operator/calendar/write': 'GET',
    '/operator/calendar/write/script': 'GET',
    '/operator/calendar/write/session': 'POST',
    '/operator/calendar/write/start': 'POST',
    '/operator/calendar/write/callback': 'GET',
}


def _reply(start, status, code):
    body = json.dumps({'status': code, 'pilot_started': False},
                      separators=(',', ':')).encode('ascii')
    start(status, [('Content-Type', 'application/json'),
                  ('Content-Length', str(len(body))),
                  ('Cache-Control', 'no-store'),
                  ('Referrer-Policy', 'no-referrer')])
    return [body]


def _runtime(env):
    # Preserve the exact restricted TEST DSN construction. No owner password,
    # arbitrary origin or new principal can be supplied by an HTTP request.
    from .current_test_supervisor_wsgi import prepared_environment
    from .google_integration_runtime import GoogleIntegrationRuntime
    configured = prepared_environment(env)
    # Login renewal must use existing approved principals, never first-user
    # bootstrap or a stale browser-pairing enrollment ceremony.
    configured['NEXUS_GOOGLE_ENROLLMENT_ENABLED'] = '0'
    consent = env.get('NEXUS_V6_GOOGLE_CONSENT_ENABLED') == 'YES'
    reader = None
    if consent:
        from .google_host_read_reader import build_host_reader
        from .google_readonly import _http_get_json
        def reader(oauth):
            return build_host_reader(oauth=oauth, page_loader=_http_get_json,
                                     enabled=True)
    return GoogleIntegrationRuntime(
        configured, dsn_setting='NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN',
        read_reader_factory=reader, manual_read_check=consent)


def _write_runtime(env):
    from .current_test_supervisor_wsgi import prepared_environment
    from .google_write_enrollment_runtime import GoogleWriteEnrollmentRuntime
    configured = prepared_environment(env)
    # The V6 route must never renew/use the expired legacy WRITE policy.
    configured['NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED'] = '1'
    return GoogleWriteEnrollmentRuntime(
        configured, dsn_setting='NEXUS_V6_GOOGLE_WRITE_POSTGRES_DSN')


class V6LoginOnlyApplication:
    def __init__(self, env, *, runtime_factory=_runtime, write_runtime_factory=_write_runtime):
        self._env = env
        self._factory = runtime_factory
        self._lock = Lock()
        self._app = None
        self._write_factory = write_runtime_factory
        self._write_app = None

    def __call__(self, e, start):
        path, method = e.get('PATH_INFO'), e.get('REQUEST_METHOD')
        if path == '/healthz' and method == 'GET':
            return _reply(start, '200 OK', 'login_only_not_operational')
        # Default-off consent never admits a scheduling/supervisor/Meta route.
        routes = dict(ROUTES)
        if self._env.get('NEXUS_V6_GOOGLE_CONSENT_ENABLED') == 'YES':
            routes.update(CONSENT_ROUTES)
        if path not in routes:
            return _reply(start, '404 Not Found', 'route_unavailable')
        if method != routes[path]:
            return _reply(start, '405 Method Not Allowed', 'method_not_allowed')
        if (self._env.get('NEXUS_V6_LOGIN_ONLY_ENABLED') != 'YES'
                or self._env.get('RENDER_SERVICE_ID') != SERVICE
                or self._env.get('NEXUS_GOOGLE_ORIGIN') != ORIGIN
                or e.get('wsgi.url_scheme') != 'https'
                or e.get('HTTP_HOST') != ORIGIN.split('://', 1)[1]
                or e.get('HTTP_ORIGIN') not in (None, ORIGIN)):
            return _reply(start, '403 Forbidden', 'login_unavailable')
        try:
            with self._lock:
                if path.startswith('/operator/calendar/write'):
                    if self._env.get('NEXUS_V6_GOOGLE_WRITE_ISOLATED_ENABLED') != 'YES':
                        return _reply(start, '503 Service Unavailable', 'v6_write_disabled')
                    if self._write_app is None:
                        self._write_app = self._write_factory(dict(self._env))
                    app = self._write_app
                else:
                    if self._app is None:
                        self._app = self._factory(dict(self._env))
                    app = self._app
        except Exception:
            return _reply(start, '503 Service Unavailable', 'login_unavailable')
        # Do not catch and replay a callback if downstream I/O is uncertain.
        return app(e, start)


application = V6LoginOnlyApplication(os.environ)
