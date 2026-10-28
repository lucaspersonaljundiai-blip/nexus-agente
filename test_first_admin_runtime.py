"""Real host/core/HTTP construction; fake database boundary, no Google exchange.

These regressions do not provision a durable approval or claim an OAuth E2E.
"""
import base64
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import Mock, patch

from nexus_adaptacao import google_integration_runtime as gi
from nexus_adaptacao.google_operator_login import SupervisedFirstAdmin


class FirstAdminRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.approval = SupervisedFirstAdmin('approval', 'verified-sub', 'operator',
            'clinic', 'calendar', self.now + timedelta(minutes=4))
        self.env = {
            'NEXUS_GOOGLE_OAUTH_ENABLED': '1',
            'NEXUS_GOOGLE_CLIENT_ID': '1234567890-fixture.apps.googleusercontent.com',
            'NEXUS_GOOGLE_CLIENT_SECRET': 'GOCSPX-' + 's' * 32,
            'NEXUS_GOOGLE_ORIGIN': 'https://pilot.example.test',
            'NEXUS_GOOGLE_BINDINGS_JSON': json.dumps([['operator', 'clinic', 'calendar', 'verified-sub']]),
            'NEXUS_GOOGLE_ENCRYPTION_KEY_B64': base64.b64encode(b'e' * 32).decode(),
            'NEXUS_GOOGLE_INDEX_KEY_B64': base64.b64encode(b'i' * 32).decode(),
            'NEXUS_META_POSTGRES_DSN': 'postgresql://fixture.invalid/test',
        }
        self.connect = Mock(side_effect=AssertionError('No database'))
        self.flow = Mock(side_effect=AssertionError('No provider'))
        self.certs = {'fixture': 'synthetic-certificate-' + 'x' * 40}

    def build(self, **kwargs):
        return gi.build_runtime(self.env, now=self.now, certificates=self.certs,
            certificates_valid_until=self.now + timedelta(minutes=5),
            connect=self.connect, flow_factory=self.flow, **kwargs)

    def request(self, runtime, **changes):
        e = {'PATH_INFO': '/operator/login', 'REQUEST_METHOD': 'GET',
            'wsgi.url_scheme': 'https', 'HTTP_HOST': 'pilot.example.test',
            'QUERY_STRING': '', 'CONTENT_LENGTH': '0'} | changes
        out = {}
        body = b''.join(runtime(e, lambda s,h: out.update(status=s, headers=h)))
        return out['status'], json.loads(body)

    def test_real_composition_forwards_exact_trusted_approval_without_io(self):
        _, login = self.build(bootstrap=self.approval)
        self.assertIs(login.bootstrap, self.approval)
        # Exercise the actual core begin boundary with only intent persistence replaced.
        with patch.object(login.core.repository, 'put_intent') as put:
            login.core.begin(bootstrap=login.bootstrap)
        self.assertIs(put.call_args.args[0].bootstrap, self.approval)
        self.connect.assert_not_called()
        self.flow.assert_not_called()

    def test_default_composition_remains_normal_login_without_implicit_enrollment(self):
        self.env['NEXUS_GOOGLE_FIRST_ADMIN'] = 'untrusted-environment-value'
        _, login = self.build()
        self.assertIsNone(login.bootstrap)
        self.connect.assert_not_called()

    def test_rejects_wrong_binding_type_and_expired_approval_before_storage(self):
        bad = [object(), replace(self.approval, expires_at=self.now)]
        for field in ('operator_id', 'clinic_id', 'calendar_id', 'expected_subject'):
            bad.append(replace(self.approval, **{field: 'foreign'}))
        for approval in bad:
            with self.subTest(approval=type(approval).__name__), patch.object(gi, 'build_storage_dependencies') as storage:
                with self.assertRaisesRegex(ValueError, 'Supervised login approval unavailable'):
                    self.build(bootstrap=approval)
                storage.assert_not_called()

    def test_runtime_propagates_host_approval_and_ignores_request_identity(self):
        def app(e, start):
            start('200 OK', [])
            return [b'{}']
        builder = Mock(return_value=(app, app))
        runtime = gi.GoogleIntegrationRuntime(self.env,
            bootstrap=self.approval, builder=builder,
            cert_fetch=lambda now: (self.certs, now + timedelta(minutes=5)))
        self.request(runtime, bootstrap='foreign', HTTP_X_NEXUS_FIRST_ADMIN='foreign')
        self.assertIs(builder.call_args.kwargs['bootstrap'], self.approval)

    def test_disabled_host_does_not_fetch_build_or_connect(self):
        fetch, builder = Mock(), Mock()
        runtime = gi.GoogleIntegrationRuntime({}, bootstrap=self.approval,
            cert_fetch=fetch, builder=builder)
        status, _ = self.request(runtime)
        self.assertTrue(status.startswith('503'))
        fetch.assert_not_called()
        builder.assert_not_called()
        self.connect.assert_not_called()

    def test_cached_http_still_rejects_expired_approval_before_intent(self):
        _, login = self.build(bootstrap=self.approval)
        # Cache does not override the existing core's per-login expiry enforcement.
        login.core.clock = lambda: self.approval.expires_at
        with patch.object(login.core.repository, 'put_intent') as put:
            with self.assertRaises(PermissionError):
                login.core.begin(bootstrap=login.bootstrap)
            put.assert_not_called()

    def test_existing_custom_builder_keeps_its_original_keyword_contract(self):
        def app(e, start):
            start('200 OK', [])
            return [b'{}']
        def builder(env, *, now, certificates, certificates_valid_until):
            return app, app
        runtime = gi.GoogleIntegrationRuntime(self.env, builder=builder,
            cert_fetch=lambda now: (self.certs, now + timedelta(minutes=5)))
        self.assertTrue(self.request(runtime)[0].startswith('200'))


if __name__ == '__main__':
    unittest.main()
