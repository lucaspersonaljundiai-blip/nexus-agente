"""Opt-in login for an existing operator, with no pilot/provider routes.

The V5 supervisor is never constructed. Its journal/fence is not edited.
Existing OIDC, principal approval, CSRF, cookies and session storage stay in
the reviewed Google runtime. No enrollment, Calendar or Meta route is exposed.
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
    return GoogleIntegrationRuntime(
        configured, dsn_setting='NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN')


class V6LoginOnlyApplication:
    def __init__(self, env, *, runtime_factory=_runtime):
        self._env = env
        self._factory = runtime_factory
        self._lock = Lock()
        self._app = None

    def __call__(self, e, start):
        path, method = e.get('PATH_INFO'), e.get('REQUEST_METHOD')
        if path == '/healthz' and method == 'GET':
            return _reply(start, '200 OK', 'login_only_not_operational')
        # Deny provider/supervisor/Meta routes BEFORE constructing a runtime.
        if path not in ROUTES:
            return _reply(start, '404 Not Found', 'route_unavailable')
        if method != ROUTES[path]:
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
                if self._app is None:
                    self._app = self._factory(dict(self._env))
                app = self._app
        except Exception:
            return _reply(start, '503 Service Unavailable', 'login_unavailable')
        # Do not catch and replay a callback if downstream I/O is uncertain.
        return app(e, start)


application = V6LoginOnlyApplication(os.environ)
