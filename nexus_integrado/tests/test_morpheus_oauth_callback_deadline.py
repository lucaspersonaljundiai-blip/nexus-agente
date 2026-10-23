"""Independent callback deadline regression: synthetic data, no network or PG."""
from dataclasses import replace
from datetime import timedelta
import unittest
from unittest.mock import patch
import test_google_oauth_backend_http as fixtures
import test_google_oauth_identity_http as oidc_fixtures
from nexus_adaptacao.google_oauth_identity import GoogleIdentityVerifier


class CallbackDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.BackendTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(patch.stopall)
        patch('socket.socket', side_effect=AssertionError('Network forbidden')).start()

    def scenario(self, *, stage, seconds, session_seconds=1800):
        self.f.ctx = replace(self.f.ctx, expires_at=self.f.now + timedelta(seconds=session_seconds))
        original_verify = self.f.verify
        def verify(tokens, context):
            if stage == 'verify':
                self.f.now += timedelta(seconds=seconds)
            return original_verify(tokens, context)
        def flow(*args, **kwargs):
            result = fixtures.FakeFlow(self.f, *args, **kwargs)
            original_fetch = result.fetch_token
            def fetch(**kw):
                original_fetch(**kw)
                if stage == 'exchange':
                    self.f.now += timedelta(seconds=seconds)
            result.fetch_token = fetch
            return result
        self.f.app = self.f.build(flow_factory=flow, verify_account=verify)
        state = self.f.begin()
        return self.f.callback(state), state

    def rejected(self, **kwargs):
        result, state = self.scenario(**kwargs)
        self.assertEqual(403, result['status'])
        self.assertEqual('account_binding_unverified', result['body']['error'])
        self.assertEqual([], self.f.vault.calls)
        self.assertTrue(self.f.store.binding_available(self.f.ctx))
        self.assertIn(self.f.callback(state)['status'], (401, 403))
        self.assertEqual(1, len(self.f.exchange_calls))

    def test_intent_expires_during_exchange(self):
        self.rejected(stage='exchange', seconds=601)

    def test_session_expires_during_exchange(self):
        self.rejected(stage='exchange', seconds=61, session_seconds=60)

    def test_intent_expires_during_account_verification(self):
        self.rejected(stage='verify', seconds=601)

    def test_session_expires_during_account_verification(self):
        self.rejected(stage='verify', seconds=61, session_seconds=60)

    def test_exact_intent_deadline_is_rejected(self):
        self.rejected(stage='exchange', seconds=600)

    def test_exact_session_deadline_is_rejected(self):
        self.rejected(stage='verify', seconds=60, session_seconds=60)

    def test_exchange_before_deadline_still_stores_once(self):
        result, state = self.scenario(stage='exchange', seconds=59, session_seconds=60)
        self.assertEqual(200, result['status'])
        self.assertEqual(1, len(self.f.vault.calls))
        self.assertEqual(403, self.f.callback(state)['status'])
        self.assertEqual(1, len(self.f.exchange_calls))

    def test_verification_before_deadline_still_stores_once(self):
        result, _ = self.scenario(stage='verify', seconds=59, session_seconds=60)
        self.assertEqual(200, result['status'])
        self.assertEqual(1, len(self.f.vault.calls))


@unittest.skipUnless(oidc_fixtures.identity_fixtures.HAS_GOOGLE_AUTH,
                     'Official google-auth required for OIDC regression')
class OIDCVerificationDeadlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        oidc_fixtures.IdentityHTTPTests.setUpClass()

    def scenario(self, seconds):
        f = oidc_fixtures.IdentityHTTPTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.f.ctx = replace(f.f.ctx, expires_at=f.f.now + timedelta(seconds=60))
        original = GoogleIdentityVerifier.verify
        def slow_verify(verifier, **kwargs):
            proof = original(verifier, **kwargs)
            f.f.now += timedelta(seconds=seconds)
            return proof
        with patch.object(GoogleIdentityVerifier, 'verify', slow_verify):
            result = f.callback(f.begin())
        return f, result

    def test_oidc_verification_finishing_at_session_deadline_never_stores(self):
        f, result = self.scenario(60)
        self.assertEqual(403, result['status'])
        self.assertEqual([], f.f.vault.calls)
        self.assertTrue(f.f.store.binding_available(f.f.ctx))

    def test_oidc_verification_before_session_deadline_stores(self):
        f, result = self.scenario(59)
        self.assertEqual(200, result['status'])
        self.assertEqual(1, len(f.f.vault.calls))
