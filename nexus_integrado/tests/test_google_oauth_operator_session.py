"""Offline synthetic repository only; no human login or Google proof asserted."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import unittest
from unittest.mock import Mock

from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_operator_session import (
    AuthenticatedOperatorSession, COOKIE_NAME, GoogleOAuthOperatorSessionResolver,
    OperatorSessionRejected,
)

NOW = datetime(2026, 10, 23, 12, tzinfo=timezone.utc)
ORIGIN = 'https://nexus-test.example.invalid'
TOKEN = 'a' * 43  # fixture, not an issued credential
COOKIE = COOKIE_NAME + '=' + TOKEN


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.context = OperatorContext('s' * 48, 'operator-test', 'clinic-test',
            'test-calendar@example.invalid', 'synthetic-account-subject',
            'c' * 48, NOW + timedelta(minutes=30))
        self.record = AuthenticatedOperatorSession(self.context, NOW, False, True)
        self.load = Mock(return_value=self.record)
        self.clock = Mock(return_value=NOW)
        self.resolver = GoogleOAuthOperatorSessionResolver(
            origin=ORIGIN, load_session_by_digest=self.load, clock=self.clock)
        self.env = {'wsgi.url_scheme': 'https', 'HTTP_HOST': ORIGIN[8:],
                    'HTTP_COOKIE': COOKIE}

    _DEFAULT = object()

    def reject(self, env=_DEFAULT):
        with self.assertRaises(OperatorSessionRejected) as got:
            self.resolver(self.env if env is self._DEFAULT else env)
        self.assertEqual('Operator session required', str(got.exception))
        self.assertIsNone(got.exception.__cause__)

    def test_valid_record_returns_server_context_and_digest_only(self):
        self.assertIs(self.context, self.resolver(self.env))
        self.load.assert_called_once_with(sha256(
            b'nexus-operator-session-v1\x00' + TOKEN.encode()).digest())
        self.assertEqual(2, self.clock.call_count)

    def test_identity_headers_and_query_never_override_context(self):
        env = dict(self.env, HTTP_X_OPERATOR='attacker', HTTP_X_CLINIC='attacker',
                   HTTP_X_GOOGLE_ACCOUNT='attacker', QUERY_STRING='clinic=attacker')
        self.assertIs(self.context, self.resolver(env))

    def test_forwarded_https_cannot_replace_trusted_scheme(self):
        self.reject(dict(self.env, **{'wsgi.url_scheme': 'http',
                                     'HTTP_X_FORWARDED_PROTO': 'https'}))
        self.load.assert_not_called()

    def test_forwarded_host_cannot_replace_trusted_host(self):
        self.reject(dict(self.env, HTTP_HOST='attacker.invalid',
                         HTTP_X_FORWARDED_HOST=ORIGIN[8:]))
        self.load.assert_not_called()

    def test_missing_and_non_dict_environ(self):
        for env in ({}, None, [], 'secret'):
            with self.subTest(env=type(env).__name__): self.reject(env)
        self.load.assert_not_called()

    def test_cookie_ambiguity_types_controls_and_limits(self):
        for raw in (None, b'cookie', [], 1, '', COOKIE+';'+COOKIE,
                    COOKIE+', '+COOKIE, COOKIE+'\n', COOKIE+'\x00', COOKIE+'\t',
                    COOKIE+'é', COOKIE_NAME+'="'+TOKEN+'"',
                    COOKIE_NAME+'='+TOKEN+'=', COOKIE_NAME+'='+('a'*42),
                    COOKIE_NAME+'='+('a'*129), COOKIE_NAME+'='+TOKEN+'%41',
                    'bad', COOKIE+';',
                    COOKIE+'; x=1; x=2', COOKIE+'; '+ 'x'*8192,
                    COOKIE+';'+';'.join('x%d=1'%i for i in range(64))):
            with self.subTest(raw_type=type(raw).__name__, length=len(raw) if isinstance(raw,(str,bytes,list)) else 0):
                self.reject(dict(self.env, HTTP_COOKIE=raw))
        self.load.assert_not_called()

    def test_unrelated_valid_cookies_allowed(self):
        self.assertIs(self.context, self.resolver(dict(self.env,
            HTTP_COOKIE='other=value; '+COOKIE+'; empty=')))

    def test_missing_target_cookie(self):
        self.reject(dict(self.env, HTTP_COOKIE='other=value'))
        self.load.assert_not_called()

    def test_repository_unknown_and_wrong_record_types(self):
        for record in (None, {}, self.context, True):
            self.load.return_value = record
            self.reject()

    def test_revoked_unauthorized_and_nonboolean_flags(self):
        for fields in ({'revoked':True}, {'revoked':0}, {'revoked':None},
                       {'google_link_authorized':False},
                       {'google_link_authorized':1}, {'google_link_authorized':'true'}):
            self.load.return_value = replace(self.record, **fields)
            self.reject()

    def test_expiry_exact_boundary_and_prior_expiry(self):
        for expiry in (NOW, NOW-timedelta(seconds=1)):
            self.load.return_value = replace(self.record,
                context=replace(self.context, expires_at=expiry))
            self.reject()

    def test_future_naive_or_wrong_authentication_timestamp(self):
        for value in (NOW+timedelta(seconds=1), NOW.replace(tzinfo=None), 'now', None):
            self.load.return_value = replace(self.record, authenticated_at=value)
            self.reject()

    def test_lookup_expiry_and_clock_rollback_rejected(self):
        for times in ([NOW,self.context.expires_at], [NOW,NOW-timedelta(seconds=1)],
                      [NOW,NOW.replace(tzinfo=None)], [NOW,None]):
            self.clock.side_effect = times
            self.reject()

    def test_invalid_initial_clock_does_not_lookup(self):
        self.clock.return_value = None
        self.reject()
        self.load.assert_not_called()

    def test_dependency_failures_are_redacted(self):
        self.load.side_effect = RuntimeError('secret '+TOKEN)
        self.reject()
        self.assertNotIn(TOKEN, repr(self.resolver))
        self.assertNotIn(self.context.expected_google_account, repr(self.record))

    def test_invalid_configuration_rejected_without_lookup(self):
        for origin in ('http://example.invalid', ORIGIN+'/', ORIGIN+'/path',
                       ORIGIN+'?x=y', ORIGIN+'#frag',
                       'https://user:secret@example.invalid', ORIGIN+':444',
                       ORIGIN+'\n', 'https://', None, 1):
            with self.subTest(origin=origin):
                with self.assertRaisesRegex(ValueError, '^Invalid trusted operator session configuration$'):
                    GoogleOAuthOperatorSessionResolver(origin=origin,
                        load_session_by_digest=self.load)
        self.load.assert_not_called()


class BackendCompositionTests(unittest.TestCase):
    """Existing backend with entirely synthetic provider/vault/session fixtures."""
    def setUp(self):
        from test_google_oauth_backend_http import BackendTests
        self.backend = BackendTests(methodName='runTest')
        self.backend.setUp()
        self.addCleanup(self.backend.doCleanups)
        self.record = AuthenticatedOperatorSession(self.backend.ctx, NOW, False, True)
        self.load = Mock(return_value=self.record)
        self.resolver = GoogleOAuthOperatorSessionResolver(origin=ORIGIN,
            load_session_by_digest=self.load, clock=lambda:self.backend.now)
        self.backend.app = self.backend.build(resolve_operator=self.resolver)

    def test_missing_session_denied_before_state_or_exchange(self):
        r = self.backend.call(HTTP_COOKIE='')
        self.assertEqual(401, r['status'])
        self.assertEqual({}, self.backend.store._items)
        self.assertEqual([], self.backend.factory_calls)
        self.assertEqual([], self.backend.exchange_calls)
        self.load.assert_not_called()

    def test_revoked_session_denied_before_state_or_exchange(self):
        self.load.return_value = replace(self.record, revoked=True)
        r = self.backend.call(HTTP_COOKIE=COOKIE)
        self.assertEqual(401, r['status'])
        self.assertEqual({}, self.backend.store._items)
        self.assertEqual([], self.backend.exchange_calls)

    def test_synthetic_success_remains_not_google_connected(self):
        from urllib.parse import parse_qs, urlsplit
        r = self.backend.call(HTTP_COOKIE=COOKIE)
        self.assertEqual(303, r['status'])
        state = parse_qs(urlsplit(r['headers']['Location']).query)['state'][0]
        r = self.backend.callback(state, HTTP_COOKIE=COOKIE)
        self.assertEqual(200, r['status'])
        self.assertTrue(r['body']['token_storage_acknowledged'])
        self.assertFalse(r['body']['google_connected'])
        self.assertEqual(1, len(self.backend.exchange_calls))

    def test_revocation_between_start_callback_preserves_state_and_no_exchange(self):
        from urllib.parse import parse_qs, urlsplit
        r = self.backend.call(HTTP_COOKIE=COOKIE)
        state = parse_qs(urlsplit(r['headers']['Location']).query)['state'][0]
        self.load.return_value = replace(self.record, revoked=True)
        r = self.backend.callback(state, HTTP_COOKIE=COOKIE)
        self.assertEqual(401, r['status'])
        self.assertEqual(1, len(self.backend.store._items))
        self.assertEqual([], self.backend.exchange_calls)

    def test_default_disabled_backend_never_resolves_session(self):
        self.backend.app = self.backend.build(resolve_operator=self.resolver, exchange_enabled=False)
        r = self.backend.call(HTTP_COOKIE=COOKIE)
        self.assertEqual(503, r['status'])
        self.load.assert_not_called()


if __name__ == '__main__':
    unittest.main()
