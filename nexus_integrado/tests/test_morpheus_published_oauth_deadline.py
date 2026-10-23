"""Published host -> OAuth callback -> real RSA verification, offline fixtures.

Injected session, token exchange, certificate fetch and vault are synthetic.
No Google consent, PostgreSQL, deployed request or Calendar operation is tested.
"""
from dataclasses import replace
from datetime import timedelta
import unittest
from unittest.mock import Mock, patch

import test_google_oauth_identity_http as fixtures
from nexus_adaptacao import google_integration_runtime as runtime
from nexus_adaptacao.google_oauth_identity import GoogleIdentityVerifier


@unittest.skipUnless(fixtures.identity_fixtures.HAS_GOOGLE_AUTH,
                     'Official google-auth required')
class PublishedHostDeadlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.IdentityHTTPTests.setUpClass()

    def setUp(self):
        self.f = fixtures.IdentityHTTPTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.f.ctx = replace(self.f.f.ctx,
                               expires_at=self.f.f.now + timedelta(seconds=60))
        backend = self.f.f.app
        self.cert_fetch = Mock(return_value=(
            {'fixture-key': fixtures.identity_fixtures.SignedFixtureTests.public},
            self.f.f.now + timedelta(minutes=5)))
        self.builder = Mock(return_value=(backend, Mock(side_effect=AssertionError('Login route forbidden'))))
        env = {name: 'synthetic-not-a-real-setting' for name in runtime._REQUIRED}
        env.update(NEXUS_GOOGLE_OAUTH_ENABLED='1', NEXUS_GOOGLE_ORIGIN=fixtures.http.ORIGIN)
        self.f.f.app = runtime.GoogleIntegrationRuntime(env,
            cert_fetch=self.cert_fetch, builder=self.builder)
        clock_patch = patch.object(runtime, 'datetime')
        clock = clock_patch.start()
        clock.now.side_effect = lambda zone: self.f.f.now
        self.addCleanup(clock_patch.stop)

    def callback_after_verification(self, seconds):
        state = self.f.begin()
        original = GoogleIdentityVerifier.verify
        def verify(verifier, **kwargs):
            proof = original(verifier, **kwargs)
            self.f.f.now += timedelta(seconds=seconds)
            return proof
        with patch.object(GoogleIdentityVerifier, 'verify', verify):
            result = self.f.callback(state)
        self.cert_fetch.assert_called_once()
        self.builder.assert_called_once()
        self.assertEqual(1, len(self.f.f.exchange_calls))
        self.assertFalse(result['body']['google_connected'])
        return state, result

    def reject_expired(self, seconds):
        state, result = self.callback_after_verification(seconds)
        self.assertEqual(403, result['status'])
        self.assertEqual([], self.f.f.vault.calls)
        self.assertTrue(self.f.f.store.binding_available(self.f.f.ctx))
        self.assertIn(self.f.callback(state)['status'], (401, 403))
        self.assertEqual(1, len(self.f.f.exchange_calls))

    def test_cached_host_rejects_identity_finishing_at_session_deadline(self):
        self.reject_expired(60)

    def test_cached_host_rejects_identity_finishing_after_session_deadline(self):
        self.reject_expired(61)

    def test_cached_host_accepts_valid_callback_once(self):
        state, result = self.callback_after_verification(59)
        self.assertEqual(200, result['status'])
        self.assertEqual(1, len(self.f.f.vault.calls))
        self.assertEqual(403, self.f.callback(state)['status'])
        self.assertEqual(1, len(self.f.f.vault.calls))

    def test_failed_certificate_refresh_never_exchanges_or_stores(self):
        state = self.f.begin()
        self.f.f.now += timedelta(minutes=5)
        self.cert_fetch.side_effect = RuntimeError('synthetic-certificate-unavailable')
        result = self.f.callback(state)
        self.assertEqual(503, result['status'])
        self.assertEqual('oauth_host_unavailable', result['body']['error'])
        self.assertEqual([], self.f.f.exchange_calls)
        self.assertEqual([], self.f.f.vault.calls)
        self.assertEqual(2, self.cert_fetch.call_count)


if __name__ == '__main__':
    unittest.main()
