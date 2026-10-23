"""Real AES-GCM; PostgreSQL DBAPI contract SIMULATION, not engine validation."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json
import unittest

from nexus_adaptacao.google_oauth_backend_http import _Intent, VerifiedAccountBinding
from nexus_adaptacao.google_oauth_official_exchange import PendingClinicGoogleTokens
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, PostgresOAuthStorage, SCHEMA_SQL
import test_google_oauth_backend_http as fixtures


class FixtureKeys:
    def active(self):
        return "fixture-only", b"e" * 32
    def get(self, key_id):
        if key_id != "fixture-only":
            raise KeyError("unknown")
        return b"e" * 32


class ContractDatabase:
    """Deliberately narrow fake; does not validate SQL syntax, PG isolation or durability."""
    def __init__(self):
        self.data = {"intents": {}, "locks": {}, "tokens": {}, "preflight": {}}
        self.calls = []
        self.commits = self.rollbacks = self.connections = 0
        self.fail_commit = self.fail_execute = False
        self.autocommit = False
    def connect(self):
        self.connections += 1
        return ContractConnection(self)


class ContractConnection:
    def __init__(self, db):
        self.db, self.data = db, deepcopy(db.data)
        self.autocommit = db.autocommit
        self.result = None
    def cursor(self):
        return self
    def close(self):
        pass
    def commit(self):
        self.db.commits += 1
        self.db.data = self.data
        if self.db.fail_commit:
            # Simulate committed write followed by lost acknowledgement.
            raise TimeoutError("synthetic-sensitive-driver-error")
    def rollback(self):
        self.db.rollbacks += 1
    def fetchone(self):
        return self.result
    def execute(self, sql, params):
        self.db.calls.append((sql, params))
        if self.db.fail_execute:
            raise RuntimeError("synthetic-sensitive-driver-error")
        self.result = None
        if sql.startswith("INSERT INTO nexus_oauth_v1.preflight"):
            state, claims, expiry = params
            if state in self.data["preflight"]:
                raise ValueError("duplicate")
            self.data["preflight"][state] = claims, expiry
        elif sql.startswith("DELETE FROM nexus_oauth_v1.preflight"):
            state, claims = params
            row = self.data["preflight"].get(state)
            if row and row[0] == claims:
                self.result = (self.data["preflight"].pop(state)[1],)
        elif sql.startswith("DELETE FROM nexus_oauth_v1.intents WHERE expires_at"):
            self.data["intents"] = {k:v for k,v in self.data["intents"].items() if v[1] > params[0]}
        elif sql.startswith("INSERT INTO nexus_oauth_v1.intents"):
            state, owner, expiry, *envelope = params
            if state in self.data["intents"]:
                raise ValueError("duplicate")
            self.data["intents"][state] = (owner, expiry, tuple(envelope))
        elif sql.startswith("DELETE FROM nexus_oauth_v1.intents WHERE state_hash"):
            state, owner = params
            row = self.data["intents"].get(state)
            if row and row[0] == owner:
                self.result = self.data["intents"].pop(state)[2]
        elif sql.startswith("SELECT 1"):
            self.result = (1,) if params[0] in self.data["locks"] else None
        elif sql.startswith("INSERT INTO nexus_oauth_v1.enrollment_locks"):
            binding, owner = params
            if binding not in self.data["locks"]:
                self.data["locks"][binding] = owner
                self.result = (binding,)
        elif sql.startswith("DELETE FROM nexus_oauth_v1.enrollment_locks"):
            binding, owner = params
            if self.data["locks"].get(binding) == owner:
                del self.data["locks"][binding]
        elif sql.startswith("INSERT INTO nexus_oauth_v1.tokens"):
            binding, *envelope = params
            if binding not in self.data["tokens"]:
                self.data["tokens"][binding] = tuple(envelope)
                self.result = (binding,)
        else:
            raise AssertionError("Unmodelled SQL")


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.BackendTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.ctx = self.fixture.ctx
        self.db = ContractDatabase()
        self.cipher = EnvelopeCipher(FixtureKeys())
        self.store = self.new_store()
        self.intent = _Intent(self.ctx, "state" * 12, "pkce" * 16, fixtures.NOW + timedelta(minutes=5))
        self.binding = VerifiedAccountBinding(self.ctx.clinic_id, self.ctx.calendar_id, self.ctx.expected_google_account)
        self.tokens = PendingClinicGoogleTokens(self.ctx.clinic_id, self.ctx.calendar_id, fixtures.ACCESS, fixtures.REFRESH, fixtures.NOW + timedelta(hours=1), (fixtures.SCOPE,))
    def new_store(self):
        return PostgresOAuthStorage(self.db.connect, self.cipher, clock=lambda: fixtures.NOW, index_key=b"i"*32)

    def test_no_constructor_io_or_schema_mutation(self):
        self.assertEqual(0, self.db.connections)
        self.assertIn("TIMESTAMPTZ", SCHEMA_SQL)
        self.assertIn("PRIMARY KEY", SCHEMA_SQL)
        self.assertNotIn(fixtures.ACCESS, repr(self.store))

    def test_real_encryption_random_nonce_roundtrip(self):
        a = self.cipher.seal("tokens", b"binding", b"synthetic-secret")
        b = self.cipher.seal("tokens", b"binding", b"synthetic-secret")
        self.assertNotEqual(a[1], b[1])
        self.assertNotIn(b"synthetic-secret", a[2])
        self.assertEqual(b"synthetic-secret", self.cipher.open("tokens", b"binding", a))

    def test_tamper_wrong_context_purpose_and_key_fail(self):
        e = self.cipher.seal("tokens", b"binding", b"synthetic-secret")
        cases = [("other", b"binding", e), ("tokens", b"other", e),
                 ("tokens", b"binding", ("unknown", e[1], e[2])),
                 ("tokens", b"binding", (e[0], e[1], e[2][:-1] + bytes([e[2][-1]^1])))]
        for purpose, locator, envelope in cases:
            with self.subTest(purpose=purpose), self.assertRaisesRegex(RuntimeError, "Encrypted record unavailable"):
                self.cipher.open(purpose, locator, envelope)

    def test_missing_key_fails_before_database(self):
        class Missing(FixtureKeys):
            def active(self):
                raise RuntimeError("secret text")
        self.store._cipher = EnvelopeCipher(Missing())
        with self.assertRaisesRegex(RuntimeError, "Encryption unavailable"):
            self.store.put(self.intent, fixtures.NOW)
        self.assertEqual(0, self.db.connections)

    def test_wrong_key_size_and_index_key_rejected(self):
        class Wrong(FixtureKeys):
            def active(self):
                return "fixture", b"short"
        with self.assertRaises(RuntimeError):
            EnvelopeCipher(Wrong()).seal("tokens", b"id", b"data")
        with self.assertRaises(ValueError):
            PostgresOAuthStorage(self.db.connect, self.cipher, clock=lambda:fixtures.NOW, index_key=b"short")

    def test_intent_reconstructed_store_and_replay_contract(self):
        self.store.put(self.intent, fixtures.NOW)
        reconstructed = self.new_store()
        self.assertEqual(self.intent.state, reconstructed.take(self.intent.state, self.ctx, fixtures.NOW).state)
        with self.assertRaises(PermissionError):
            self.store.take(self.intent.state, self.ctx, fixtures.NOW)
        call = self.db.calls[-1]
        self.assertIn("context_hash=%s RETURNING", call[0])
        self.assertNotIn(self.intent.state, repr(self.db.calls))
        self.assertNotIn(self.intent.verifier, repr(self.db.calls))

    def test_wrong_session_preserves_valid_intent(self):
        self.store.put(self.intent, fixtures.NOW)
        with self.assertRaises(PermissionError):
            self.store.take(self.intent.state, replace(self.ctx, session_id="x"*48), fixtures.NOW)
        self.assertEqual(self.intent.state, self.store.take(self.intent.state, self.ctx, fixtures.NOW).state)

    def test_expired_claim_burns_after_commit(self):
        self.store.put(self.intent, fixtures.NOW)
        with self.assertRaises(PermissionError):
            self.store.take(self.intent.state, self.ctx, fixtures.NOW + timedelta(minutes=6))
        self.assertEqual({}, self.db.data["intents"])

    def test_corrupt_claim_burns_after_commit(self):
        self.store.put(self.intent, fixtures.NOW)
        k = next(iter(self.db.data["intents"]))
        owner, expiry, envelope = self.db.data["intents"][k]
        self.db.data["intents"][k] = owner, expiry, (envelope[0], envelope[1], b"tampered")
        with self.assertRaises(PermissionError):
            self.store.take(self.intent.state, self.ctx, fixtures.NOW)
        self.assertEqual({}, self.db.data["intents"])

    def test_lock_persists_across_instances_and_new_session_contract(self):
        self.store.acquire_binding(self.ctx)
        other = replace(self.ctx, session_id="x"*48)
        self.assertFalse(self.new_store().binding_available(other))
        with self.assertRaises(PermissionError):
            self.new_store().acquire_binding(other)
        self.new_store().release_binding(other)
        self.assertFalse(self.store.binding_available(self.ctx))
        self.store.release_binding(self.ctx)
        self.assertTrue(self.store.binding_available(self.ctx))

    def test_oidc_vault_profile_explicit_and_identity_token_not_persisted(self):
        tokens = replace(self.tokens, granted_scopes=(fixtures.SCOPE, "openid"),
                         id_token="synthetic-id-token-must-not-persist")
        with self.assertRaises(PermissionError):
            self.store.store(tokens, self.binding)
        oidc = PostgresOAuthStorage(self.db.connect, self.cipher, clock=lambda: fixtures.NOW,
                                   index_key=b"i"*32, identity_profile_enabled=True)
        with self.assertRaises(PermissionError):
            oidc.store(self.tokens, self.binding)
        self.assertTrue(oidc.store(tokens, self.binding).stored)
        locator, envelope = next(iter(self.db.data["tokens"].items()))
        decoded = json.loads(self.cipher.open("tokens", locator, envelope))
        self.assertEqual(set(decoded), {"clinic_id", "calendar_id", "access_token", "refresh_token",
                                       "expires_at", "granted_scopes", "google_account"})
        self.assertNotIn(tokens.id_token, json.dumps(decoded))
        self.assertNotIn(tokens.id_token, repr(self.db.calls))

    def test_vault_encrypted_insert_only_and_binding(self):
        self.assertTrue(self.store.store(self.tokens, self.binding).stored)
        locator, envelope = next(iter(self.db.data["tokens"].items()))
        decoded = json.loads(self.cipher.open("tokens", locator, envelope))
        self.assertEqual(fixtures.REFRESH, decoded["refresh_token"])
        self.assertNotIn(fixtures.ACCESS, repr(self.db.calls))
        self.assertNotIn(self.ctx.expected_google_account, repr(self.db.calls))
        with self.assertRaises(PermissionError):
            self.new_store().store(self.tokens, self.binding)
        self.assertEqual(1, len(self.db.data["tokens"]))

    def test_vault_rejects_scope_expiry_or_tenant_mismatch(self):
        for tokens in [replace(self.tokens, granted_scopes=("write",)), replace(self.tokens, expires_at=fixtures.NOW), replace(self.tokens, clinic_id="other")]:
            with self.subTest(tokens=tokens), self.assertRaises(PermissionError):
                self.store.store(tokens, self.binding)
        self.assertEqual(0, self.db.connections)

    def test_commit_unknown_sanitized_no_retry(self):
        self.db.fail_commit = True
        with self.assertRaisesRegex(RuntimeError, "OAuth storage unavailable") as error:
            self.store.acquire_binding(self.ctx)
        self.assertNotIn("sensitive", str(error.exception))
        self.assertEqual(1, self.db.connections)
        self.db.fail_commit = False
        self.assertFalse(self.new_store().binding_available(self.ctx))

    def test_autocommit_rejected_and_execute_error_rollback(self):
        self.db.autocommit = True
        with self.assertRaises(RuntimeError):
            self.store.acquire_binding(self.ctx)
        self.assertEqual([], self.db.calls)
        self.db.autocommit, self.db.fail_execute = False, True
        with self.assertRaises(RuntimeError):
            self.store.acquire_binding(self.ctx)
        self.assertEqual(2, self.db.rollbacks)
        self.assertEqual(0, self.db.commits)

    def test_http_composition_pg_contract_real_cipher(self):
        f = self.fixture
        f.store = f.vault = self.store
        f.app = f.build()
        state = f.begin()
        f.store = f.vault = self.new_store()
        f.app = f.build()
        result = f.callback(state)
        self.assertEqual(200, result["status"])
        self.assertFalse(result["body"]["google_connected"])
        self.assertEqual(403, f.callback(state)["status"])
        self.assertEqual(1, len(self.db.data["tokens"]))

    def test_http_unknown_vault_commit_blocks_reenrollment(self):
        f = self.fixture
        f.store = self.store
        class UnknownVault:
            def store(inner, tokens, binding):
                self.db.fail_commit = True
                try:
                    return self.store.store(tokens, binding)
                finally:
                    self.db.fail_commit = False
        f.vault = UnknownVault()
        f.app = f.build()
        self.assertEqual(503, f.callback(f.begin())["status"])
        f.store = self.new_store()
        f.app = f.build()
        self.assertEqual(409, f.call()["status"])
        self.assertEqual(1, len(self.db.data["tokens"]))

if __name__ == "__main__":
    unittest.main()
