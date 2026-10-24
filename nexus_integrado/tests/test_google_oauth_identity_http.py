"""Local WSGI composition: real RSA verification, fake token endpoint/operator/DB.

No Google network, real login, PostgreSQL engine, Render or scope grant exercised.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
import test_google_oauth_backend_http as http
import test_google_oauth_identity as identity_fixtures
from test_google_oauth_pg_storage import ContractDatabase, EnvelopeCipher, FixtureKeys
from nexus_adaptacao.google_oauth_identity import GoogleIdentityVerifier
from nexus_adaptacao.google_oauth_pg_storage import PostgresOAuthStorage
from nexus_adaptacao.google_oauth_readonly_preflight import (
    GoogleOAuthReadOnlyPreflight, oidc_nonce_for_verifier)


@unittest.skipUnless(identity_fixtures.HAS_GOOGLE_AUTH, 'Official google-auth required; integrated signature tests NOT executed')
class IdentityHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        identity_fixtures.SignedFixtureTests.setUpClass()

    def setUp(self):
        self.f = http.BackendTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.now = datetime.now(timezone.utc)
        self.f.ctx = replace(self.f.ctx, expires_at=self.f.now + timedelta(minutes=20))
        self.f.preflight = self.preflight(True)
        self.signer = identity_fixtures.SignedFixtureTests()
        self.signer.setUp()
        self.changes = {}
        self.omit_token = False
        self.granted = [http.SCOPE, 'openid']
        self.bad_signature = False
        self.exchange_delay_seconds = 0
        self.identity = GoogleIdentityVerifier(client_id=self.f.client.client_id,
            certificates={'fixture-key': identity_fixtures.SignedFixtureTests.public},
            certificates_valid_until=self.f.now + timedelta(hours=1),
            allowlist=frozenset({(self.f.ctx.operator_id, self.f.ctx.clinic_id,
                                 self.f.ctx.calendar_id, self.f.ctx.expected_google_account)}))
        self.f.app = self.build()

    def preflight(self, enabled):
        return GoogleOAuthReadOnlyPreflight(Path(self.f.tmp.name)/'state.sqlite',
            allowed_calendars_by_clinic={self.f.ctx.clinic_id:(self.f.ctx.calendar_id,)},
            client_id=self.f.client.client_id, redirect_uri=http.REDIRECT,
            identity_profile_enabled=enabled)

    def flow(self, config, **kwargs):
        self.f.factory_calls.append((config, kwargs))
        self.f.now += timedelta(seconds=self.exchange_delay_seconds)
        self.assertEqual([http.SCOPE, 'openid'], kwargs['scopes'])
        claims = dict(aud=self.f.client.client_id, sub=self.f.ctx.expected_google_account,
            nonce=oidc_nonce_for_verifier(kwargs['code_verifier']),
            at_hash=self.signer.b64(hashlib.sha256(http.ACCESS.encode()).digest()[:16]))
        if self.exchange_delay_seconds:
            claims['iat'] = int(self.f.now.timestamp())
            claims['exp'] = int(self.f.now.timestamp()) + 120
        token = self.signer.signed(claims | self.changes)
        if self.bad_signature:
            parts = token.split('.'); parts[2] = 'AAAA'; token = '.'.join(parts)
        credentials = SimpleNamespace(token=http.ACCESS, refresh_token=http.REFRESH,
            granted_scopes=self.granted, expiry=self.f.now+timedelta(hours=1),
            id_token=None if self.omit_token else token)
        def fetch_token(**kw):
            self.f.exchange_calls.append(kw)
        return SimpleNamespace(credentials=credentials, fetch_token=fetch_token)

    def build(self, **changes):
        return self.f.build(**(dict(verify_account=None, identity_profile_enabled=True,
            identity_verifier=self.identity, flow_factory=self.flow) | changes))

    def begin(self):
        with patch('socket.socket', side_effect=AssertionError('Google/network forbidden')):
            result = self.f.call()
        self.assertEqual(303, result['status'])
        params = parse_qs(urlsplit(result['headers']['Location']).query)
        self.assertEqual([http.SCOPE+' openid'], params['scope'])
        self.assertEqual(43, len(params['nonce'][0]))
        self.assertNotEqual(params['nonce'], params['code_challenge'])
        self.assertNotIn('code_verifier', params)
        self.nonce = params['nonce'][0]
        return params['state'][0]

    def callback(self, state):
        with patch('socket.socket', side_effect=AssertionError('Google/network forbidden')), \
                patch('google.auth._helpers.utcnow', side_effect=lambda:self.f.now.replace(tzinfo=None)):
            return self.f.callback(state)

    def test_signed_identity_before_vault_and_one_use_callback(self):
        state = self.begin()
        result = self.callback(state)
        self.assertEqual(200, result['status'])
        self.assertFalse(result['body']['google_connected'])
        self.assertEqual(1, len(self.f.vault.calls))
        verifier = self.f.factory_calls[0][1]['code_verifier']
        self.assertEqual(self.nonce, oidc_nonce_for_verifier(verifier))
        self.assertEqual(403, self.callback(state)['status'])
        self.assertEqual(1, len(self.f.exchange_calls))
        self.assertEqual(1, len(self.f.vault.calls))

    def test_returned_oidc_scopes_reach_verified_storage_in_either_order(self):
        for scope in (http.SCOPE + ' openid', 'openid ' + http.SCOPE):
            with self.subTest(scope=scope):
                state = self.begin()
                with patch('socket.socket', side_effect=AssertionError('Network forbidden')), \
                        patch('google.auth._helpers.utcnow', side_effect=lambda:self.f.now.replace(tzinfo=None)):
                    result = self.f.call(urlsplit(http.REDIRECT).path, 'GET',
                        urlencode({'state':state, 'code':http.CODE, 'scope':scope}))
                self.assertEqual(200, result['status'])
                self.assertEqual(403, self.callback(state)['status'])
        self.assertEqual(2, len(self.f.vault.calls))
        self.assertEqual(2, len(self.f.exchange_calls))

    def test_bad_signed_identity_never_reaches_vault(self):
        for changes in ({'nonce':'foreign'}, {'sub':'foreign'}, {'aud':'foreign'},
                        {'azp':'foreign'}, {'at_hash':'foreign'}, {'iss':'https://evil.invalid'}):
            with self.subTest(changes=changes):
                self.changes = changes
                self.assertEqual(403, self.callback(self.begin())['status'])
                self.assertEqual([], self.f.vault.calls)

    def test_exchange_issues_token_after_request_start(self):
        self.exchange_delay_seconds = 2
        self.assertEqual(200, self.callback(self.begin())['status'])
        self.assertEqual(1, len(self.f.vault.calls))

    def test_intent_expiring_during_exchange_rejected(self):
        self.exchange_delay_seconds = 601
        self.assertEqual(403, self.callback(self.begin())['status'])
        self.assertEqual([], self.f.vault.calls)

    def test_invalid_signature_never_reaches_vault(self):
        self.bad_signature = True
        self.assertEqual(403, self.callback(self.begin())['status'])
        self.assertEqual([], self.f.vault.calls)

    def test_missing_id_token_fails_closed(self):
        self.omit_token = True
        self.assertEqual(403, self.callback(self.begin())['status'])
        self.assertEqual([], self.f.vault.calls)

    def test_wrong_scope_set_fails_closed(self):
        for scopes in ([http.SCOPE], [http.SCOPE,'openid','email'], [http.SCOPE,'openid','openid']):
            with self.subTest(scopes=scopes):
                self.granted = scopes
                self.assertEqual(403, self.callback(self.begin())['status'])
        self.assertEqual([], self.f.vault.calls)

    def test_profiles_require_matching_preflight_and_real_verifier(self):
        with self.assertRaises(ValueError):
            self.build(identity_profile_enabled=False)
        with self.assertRaises(TypeError):
            self.build(verify_account=self.f.verify)
        with self.assertRaises(TypeError):
            self.build(identity_verifier=lambda *a: True)

    def test_persisted_state_rejects_cross_profile_consumption(self):
        for issued_profile in (True, False):
            source, target = self.preflight(issued_profile), self.preflight(not issued_profile)
            start = source.begin(clinic_id=self.f.ctx.clinic_id, calendar_id=self.f.ctx.calendar_id,
                                 now=self.f.now, operator_authorized_upstream=True)
            args = dict(state=start.state, pkce_verifier=start.pkce_verifier,
                        clinic_id=self.f.ctx.clinic_id, calendar_id=self.f.ctx.calendar_id,
                        now=self.f.now, code_received=True)
            with self.assertRaises(PermissionError):
                target.consume_callback(**args)
            source.consume_callback(**args)

    def test_persisted_dbapi_state_rejects_cross_profile(self):
        db = ContractDatabase()
        storage = PostgresOAuthStorage(db.connect, EnvelopeCipher(FixtureKeys()),
                                       clock=lambda:self.f.now, index_key=b'i'*32)
        profiles = [GoogleOAuthReadOnlyPreflight(
            allowed_calendars_by_clinic={self.f.ctx.clinic_id:(self.f.ctx.calendar_id,)},
            client_id=self.f.client.client_id, redirect_uri=http.REDIRECT,
            identity_profile_enabled=enabled, state_store=storage) for enabled in (False, True)]
        for source, target in (profiles, profiles[::-1]):
            start = source.begin(clinic_id=self.f.ctx.clinic_id, calendar_id=self.f.ctx.calendar_id,
                                 now=self.f.now, operator_authorized_upstream=True)
            args = dict(state=start.state, pkce_verifier=start.pkce_verifier,
                        clinic_id=self.f.ctx.clinic_id, calendar_id=self.f.ctx.calendar_id,
                        now=self.f.now, code_received=True)
            with self.assertRaises(PermissionError):
                target.consume_callback(**args)
            source.consume_callback(**args)

    def test_owner_session_still_required(self):
        state = self.begin()
        result = self.f.callback(state, HTTP_COOKIE='untrusted')
        self.assertEqual(401, result['status'])
        self.assertEqual([], self.f.exchange_calls)
        self.assertEqual([], self.f.vault.calls)

    def test_legacy_default_keeps_readonly_without_nonce(self):
        legacy = self.preflight(False)
        result = legacy.begin(clinic_id=self.f.ctx.clinic_id, calendar_id=self.f.ctx.calendar_id,
                              now=self.f.now, operator_authorized_upstream=True)
        params = parse_qs(urlsplit(result.authorization_url).query)
        self.assertEqual([http.SCOPE], params['scope'])
        self.assertNotIn('nonce', params)

    def test_signed_http_to_encrypted_vault_dbapi_simulation(self):
        db = ContractDatabase()
        cipher = EnvelopeCipher(FixtureKeys())
        storage = PostgresOAuthStorage(db.connect, cipher, clock=lambda:self.f.now,
                                       index_key=b'i'*32, identity_profile_enabled=True)
        self.f.preflight = GoogleOAuthReadOnlyPreflight(
            allowed_calendars_by_clinic={self.f.ctx.clinic_id:(self.f.ctx.calendar_id,)},
            client_id=self.f.client.client_id, redirect_uri=http.REDIRECT,
            identity_profile_enabled=True, state_store=storage)
        self.f.store = self.f.vault = storage
        self.f.app = self.build()
        result = self.callback(self.begin())
        self.assertEqual(200, result['status'])
        self.assertEqual(1,len(db.data['tokens']))
        locator,envelope = next(iter(db.data['tokens'].items()))
        data = json.loads(cipher.open('tokens',locator,envelope))
        self.assertNotIn('id_token',data)
        self.assertEqual([http.SCOPE,'openid'],data['granted_scopes'])
        self.assertEqual(self.f.ctx.expected_google_account,data['google_account'])


if __name__ == '__main__':
    unittest.main()
