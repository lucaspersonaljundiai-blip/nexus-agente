import unittest
from nexus_integrado.nexus_adaptacao.v6_login_only_wsgi import (
    V6LoginOnlyApplication, ORIGIN, SERVICE, ROUTES, CONSENT_ROUTES,
)


class LoginOnlyTests(unittest.TestCase):
    def setUp(self):
        self.env = {'NEXUS_V6_LOGIN_ONLY_ENABLED': 'YES',
                    'RENDER_SERVICE_ID': SERVICE, 'NEXUS_GOOGLE_ORIGIN': ORIGIN}
        self.calls = []
        def factory(env):
            self.calls.append('build')
            def core(e, start):
                self.calls.append(e['PATH_INFO'])
                start('200 OK', [])
                return [b'core']
            return core
        self.app = V6LoginOnlyApplication(self.env, runtime_factory=factory,
                                           write_runtime_factory=factory)

    def request(self, path, method='GET', **extra):
        e = {'PATH_INFO': path, 'REQUEST_METHOD': method,
             'wsgi.url_scheme': 'https', 'HTTP_HOST': ORIGIN.split('://')[1]}
        e.update(extra)
        statuses = []
        result = self.app(e, lambda status, headers: statuses.append(status))
        return statuses[0], b''.join(result)

    def test_only_login_routes_reach_core(self):
        for path, method in ROUTES.items():
            self.assertEqual(self.request(path, method)[0], '200 OK')
        self.assertEqual(self.calls.count('build'), 1)

    def test_consent_requires_separate_explicit_flag(self):
        for path, method in CONSENT_ROUTES.items():
            self.assertEqual(self.request(path, method)[0], '404 Not Found')
        self.assertEqual(self.calls, [])
        self.env['NEXUS_V6_GOOGLE_CONSENT_ENABLED'] = 'YES'
        for path, method in CONSENT_ROUTES.items():
            self.assertEqual(self.request(path, method)[0],
                '503 Service Unavailable' if path.startswith('/operator/calendar/write') else '200 OK')
        self.env['NEXUS_V6_GOOGLE_WRITE_ISOLATED_ENABLED'] = 'YES'
        for path, method in CONSENT_ROUTES.items():
            self.assertEqual(self.request(path, method)[0], '200 OK')
        for path in ('/operator/pilot/supervisor/start', '/webhook',
                     '/operator/calendar/write/create', '/operator/enroll',
                     '/operator/service/config'):
            self.assertEqual(self.request(path, 'POST')[0], '404 Not Found')

    def test_all_effect_and_enrollment_routes_denied_without_build(self):
        for path in ('/operator/pilot/supervisor/start', '/operator/pilot/supervisor',
                     '/operator/enroll', '/operator/identify/start',
                     '/oauth/google/start', '/oauth/google/callback',
                     '/operator/calendar/read', '/operator/calendar/write',
                     '/webhook', '/webhook/meta', '/operator/service/config'):
            for method in ('GET', 'POST'):
                self.assertEqual(self.request(path, method)[0], '404 Not Found')
        self.assertEqual(self.calls, [])

    def test_write_never_falls_back_to_read_or_legacy_factory(self):
        self.env['NEXUS_V6_GOOGLE_CONSENT_ENABLED'] = 'YES'
        self.env['NEXUS_V6_GOOGLE_WRITE_ISOLATED_ENABLED'] = 'YES'
        def unavailable(env):
            raise ValueError('missing private V6 DSN')
        self.app = V6LoginOnlyApplication(self.env,
            runtime_factory=lambda env: self.fail('legacy runtime called'),
            write_runtime_factory=unavailable)
        self.assertEqual(self.request('/operator/calendar/write')[0], '503 Service Unavailable')

    def test_disabled_wrong_service_or_origin_never_builds(self):
        for key, value in (('NEXUS_V6_LOGIN_ONLY_ENABLED', 'NO'),
                           ('RENDER_SERVICE_ID', 'wrong'),
                           ('NEXUS_GOOGLE_ORIGIN', 'https://example.com')):
            original = self.env[key]
            self.env[key] = value
            self.assertEqual(self.request('/operator/login')[0], '403 Forbidden')
            self.env[key] = original
        self.assertEqual(self.calls, [])

    def test_foreign_host_origin_and_plain_http_denied(self):
        for extra in ({'HTTP_HOST': 'example.com'},
                      {'HTTP_ORIGIN': 'https://example.com'},
                      {'wsgi.url_scheme': 'http'}):
            self.assertEqual(self.request('/operator/login', **extra)[0], '403 Forbidden')
        self.assertEqual(self.calls, [])

    def test_wrong_methods_denied_before_build(self):
        for path, method in ROUTES.items():
            self.assertEqual(self.request(path, 'POST' if method == 'GET' else 'GET')[0],
                             '405 Method Not Allowed')
        self.assertEqual(self.calls, [])

    def test_health_does_not_build_or_imply_pilot(self):
        status, body = self.request('/healthz')
        self.assertEqual(status, '200 OK')
        self.assertIn(b'"pilot_started":false', body)
        self.assertEqual(self.calls, [])

    def test_callback_query_is_delegated_once_without_replay(self):
        calls = []
        def factory(env):
            def core(e, start):
                calls.append(e['QUERY_STRING'])
                raise RuntimeError('uncertain downstream response')
            return core
        self.app = V6LoginOnlyApplication(self.env, runtime_factory=factory)
        with self.assertRaises(RuntimeError):
            self.request('/operator/login/callback', QUERY_STRING='state=synthetic&code=synthetic')
        self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
