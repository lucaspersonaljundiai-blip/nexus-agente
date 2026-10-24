"""Access-only vault snapshot: synthetic AES-GCM + DBAPI fake, no PG/network."""
from dataclasses import replace
from datetime import timedelta
import json
import unittest
from unittest.mock import patch

from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
from nexus_adaptacao.google_oauth_official_exchange import PendingClinicGoogleTokens
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, PostgresOAuthStorage
from test_google_oauth_pg_storage import ContractDatabase, ContractConnection, FixtureKeys
import test_google_oauth_backend_http as f


class ReadConnection(ContractConnection):
    def execute(self, sql, params):
        if not sql.startswith('SELECT t.key_id,t.nonce,t.ciphertext'):
            return super().execute(sql, params)
        self.db.calls.append((sql, params))
        if self.db.fail_execute:
            raise RuntimeError(f.ACCESS)
        locator, = params
        self.result = None if locator in self.data['locks'] else self.data['tokens'].get(locator)


class ReadCredentialTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket', side_effect=AssertionError('Network forbidden')).start()
        self.now = f.NOW
        self.db = ContractDatabase()
        self.db.connect = lambda: ReadConnection(self.db)
        self.cipher = EnvelopeCipher(FixtureKeys())
        self.store = PostgresOAuthStorage(self.db.connect, self.cipher,
            clock=lambda:self.now, index_key=b'i'*32)
        self.binding = VerifiedAccountBinding('clinic-test', 'calendar@example.invalid', 'synthetic-subject')
        self.tokens = PendingClinicGoogleTokens(self.binding.clinic_id,
            self.binding.calendar_id, f.ACCESS, f.REFRESH,
            self.now+timedelta(hours=1), (f.SCOPE,))
        self.store.store(self.tokens, self.binding)
        self.locator = self.store._binding(self.binding)
        self.db.calls.clear()

    def load(self):
        return self.store.load_read_credential(self.binding)

    def denied(self):
        with self.assertRaisesRegex(PermissionError, '^Stored Google read credential unavailable$') as raised:
            self.load()
        self.assertTrue(raised.exception.__suppress_context__)
        self.assertNotIn(f.ACCESS, str(raised.exception))

    def rewrite(self, change=None, raw=None):
        data = json.loads(self.cipher.open('tokens', self.locator, self.db.data['tokens'][self.locator]))
        if change:
            data.update(change)
        self.db.data['tokens'][self.locator] = self.cipher.seal('tokens', self.locator,
            raw if raw is not None else json.dumps(data).encode())

    def test_read_returns_access_only_snapshot_and_select_only(self):
        value = self.load()
        self.assertEqual(f.ACCESS, value.access_token)
        self.assertEqual((f.SCOPE,), value.granted_scopes)
        self.assertFalse(hasattr(value, 'refresh_token'))
        self.assertNotIn(f.ACCESS, repr(value))
        self.assertNotIn(self.binding.google_account, repr(value))
        self.assertTrue(all(sql.startswith('SELECT ') for sql, _ in self.db.calls))
        self.assertIn('NOT EXISTS', self.db.calls[0][0])

    def test_exact_profile_preserved_and_other_profile_denied(self):
        self.store.identity_profile_enabled = True
        self.denied()
        self.rewrite({'granted_scopes':[f.SCOPE, 'openid']})
        self.assertEqual((f.SCOPE, 'openid'), self.load().granted_scopes)

    def test_missing_foreign_and_held_binding_denied(self):
        original = self.binding
        for key in ('clinic_id', 'calendar_id', 'google_account'):
            self.binding = replace(original, **{key:'foreign'})
            self.denied()
        self.binding = original
        self.db.data['locks'][self.locator] = b'owner'
        self.denied()

    def test_wrong_plaintext_binding_and_ciphertext_tampering_denied(self):
        envelope = self.db.data['tokens'][self.locator]
        for key in ('clinic_id', 'calendar_id', 'google_account'):
            self.db.data['tokens'][self.locator] = envelope
            self.rewrite({key:'foreign'})
            self.denied()
        key, nonce, ciphertext = envelope
        self.db.data['tokens'][self.locator] = (key, nonce, ciphertext[:-1]+bytes([ciphertext[-1]^1]))
        self.denied()

    def test_expiry_rechecked_after_io_and_clock_rollback_denied(self):
        times = iter([self.now, self.tokens.expires_at-timedelta(minutes=2)])
        self.store._clock = lambda:next(times)
        self.denied()
        times = iter([self.now, self.now-timedelta(seconds=1)])
        self.denied()

    def test_malformed_schema_scope_expiry_and_tokens_denied(self):
        envelope = self.db.data['tokens'][self.locator]
        for changes in ({'extra':True}, {'access_token':''}, {'refresh_token':None},
                        {'access_token':float('nan')}, {'expires_at':'2026-10-24'},
                        {'granted_scopes':[f.SCOPE, f.SCOPE]}, {'granted_scopes':[f.SCOPE,'email']}):
            with self.subTest(changes=changes):
                self.db.data['tokens'][self.locator] = envelope
                self.rewrite(changes)
                self.denied()
        self.rewrite(raw=b'{"clinic_id":"one","clinic_id":"two"}')
        self.denied()

    def test_database_and_commit_failures_are_redacted(self):
        self.db.fail_execute = True
        self.denied()
        self.db.fail_execute = False
        self.db.fail_commit = True
        self.denied()

    def test_untyped_binding_rejected_before_query(self):
        self.binding = {'clinic_id':'clinic-test'}
        self.denied()
        self.assertEqual([], self.db.calls)


if __name__ == '__main__':
    unittest.main()
