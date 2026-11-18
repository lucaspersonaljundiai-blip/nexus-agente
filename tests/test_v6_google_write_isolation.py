"""Synthetic crypto/DBAPI boundary tests; no PG, OAuth or external grants."""
from datetime import datetime, timedelta, timezone
import base64
import json
import unittest
from unittest.mock import patch

from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault, WriteVaultRejected
from nexus_adaptacao.google_oauth_write_intents_pg import PostgresWriteOAuthIntentStore
from nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
from nexus_adaptacao.google_oauth_pg_storage import _digest
from nexus_adaptacao.google_write_storage_profile import storage_profile
from nexus_adaptacao.v6_google_write_connection import validate_v6_write_dsn, HOST, DATABASE, ROLE
import test_google_oauth_write_vault_pg as vault_model
import test_google_oauth_write_intents_pg as intent_model


def isolated_connection(base, db):
    """Reuse the synthetic transaction model, recording exact emitted V6 SQL."""
    class Isolated(base):
        def execute(self, sql, params=()):
            db.raw_sql.append(sql)
            if 'nexus_google_write_oauth_v1.' in sql:
                raise AssertionError('legacy SQL reached V6 connector')
            return super().execute(sql.replace('nexus_v6_google_write_oauth_v1.',
                                              'nexus_google_write_oauth_v1.'), params)
    return Isolated(db)


class V6VaultTests(vault_model.WriteVaultTests):
    def setUp(self):
        super().setUp()
        self.db.raw_sql = []
        self.db.connect = lambda: isolated_connection(vault_model.Connection, self.db)
        self.vault = PostgresWriteCredentialVault(self.db.connect, self.cipher,
            index_key=b'i'*32, clock=lambda: self.now, storage_profile='v6-isolated-v1')

    def test_emitted_sql_and_legacy_envelope_replay(self):
        self.store()
        self.assertTrue(any('nexus_v6_google_write_oauth_v1.credentials' in s for s in self.db.raw_sql))
        legacy = PostgresWriteCredentialVault(self.db.connect, self.cipher,
            index_key=b'i'*32, clock=lambda: self.now)
        self.assertNotEqual(legacy._binding(self.ctx), self.vault._binding(self.ctx))
        self.assertNotEqual(legacy.preview_credential_reference(self.ctx, enrollment_reference='same'),
                            self.vault.preview_credential_reference(self.ctx, enrollment_reference='same'))
        row = next(iter(self.db.tokens.values()))
        with self.assertRaises(Exception):
            legacy._decode_fields(legacy._context_fields(self.ctx), row)


class V6IntentTests(intent_model.WriteIntentTests):
    def setUp(self):
        super().setUp()
        self.db.raw_sql = []
        self.db.connect = lambda: isolated_connection(intent_model.Connection, self.db)
        self.store = PostgresWriteOAuthIntentStore(self.db.connect, self.cipher,
            index_key=b'i'*32, clock=lambda: self.now, storage_profile='v6-isolated-v1')

    def test_domains_and_emitted_sql(self):
        legacy = PostgresWriteOAuthIntentStore(self.db.connect, self.cipher,
            index_key=b'i'*32, clock=lambda: self.now)
        self.assertNotEqual(legacy._state(self.intent.state), self.store._state(self.intent.state))
        self.assertNotEqual(legacy._context(self.ctx), self.store._context(self.ctx))
        self.store.store_intent(self.intent)
        self.assertEqual(self.intent, self.claim())
        self.assertTrue(any('nexus_v6_google_write_oauth_v1.intents' in s for s in self.db.raw_sql))


class ConfigurationTests(unittest.TestCase):
    def test_v6_policy_uses_its_namespace_and_rejects_legacy_ciphertext(self):
        from test_google_oauth_pg_storage import FixtureKeys
        now = datetime(2026, 11, 16, tzinfo=timezone.utc)
        ctx = OperatorContext('s'*48, 'operator', 'clinic', 'calendar@example.invalid',
                              'subject', 'c'*48, now+timedelta(hours=1))
        fields = dict(operator_id=ctx.operator_id, clinic_id=ctx.clinic_id,
            calendar_id=ctx.calendar_id, google_account=ctx.expected_google_account,
            professional_id='professional', unit_id='unit')
        cipher = EnvelopeCipher(FixtureKeys())
        profile = storage_profile('v6-isolated-v1')
        locator = _digest(b'i'*32, profile.domain('google-write-policy-binding-v1'), list(fields.values()))
        plain = json.dumps(fields | {'policy_ref':'v6-policy', 'consent_ref':'v6-consent',
                                     'credential_ref':'a'*64}).encode()
        class Connection:
            autocommit = False
            envelope = cipher.seal(profile.domain('google-write-policy-v1'), locator, plain)
            calls = []
            def cursor(self): return self
            def execute(self, sql, params=()):
                self.calls.append(sql)
                if sql == 'SHOW transaction_isolation': self.result = ('read committed',)
                elif sql == 'SELECT clock_timestamp()': self.result = (now,)
                elif 'FROM nexus_v6_google_write_policy_v1.policies' in sql:
                    self.result = (1, now+timedelta(minutes=20), True, True,
                                   False, False, False, False, *self.envelope)
                else: raise AssertionError(sql)
            def fetchone(self): return self.result
            def commit(self): pass
            def rollback(self): pass
            def close(self): pass
        db = Connection()
        repo = PostgresWritePolicyRepository(lambda:db, cipher, index_key=b'i'*32,
            clock=lambda:now, storage_profile='v6-isolated-v1')
        policy = repo.load_policy(ctx, professional_id='professional', unit_id='unit')
        self.assertFalse(policy.create_authorized or policy.refresh_authorized)
        db.envelope = cipher.seal('google-write-policy-v1', locator, plain)
        with self.assertRaises(PermissionError):
            repo.load_policy(ctx, professional_id='professional', unit_id='unit')
        self.assertFalse(any('FROM nexus_google_write_policy_v1.' in sql for sql in db.calls))

    def test_profiles_are_fixed_and_legacy_domains_unchanged(self):
        self.assertEqual(storage_profile('legacy-v1').domain('purpose'), 'purpose')
        for invalid in ('v6', '', None, {}, 'public;DROP SCHEMA public', storage_profile('legacy-v1')):
            with self.assertRaises(ValueError):
                storage_profile(invalid)

    def test_v6_private_dsn_rejects_owner_legacy_role_and_network_options(self):
        good = f'postgresql://{ROLE}:synthetic@{HOST}/{DATABASE}'
        validate_v6_write_dsn(good)
        for bad in (good.replace(ROLE, 'nexus_inbox_teste'),
                    good.replace(ROLE, 'nexus_pilot_runtime_v1'),
                    good.replace(HOST, 'example.invalid'), good+'?sslmode=disable',
                    good+'?user=nexus_inbox_teste', good+'?options=-crole%3Downer'):
            with self.assertRaises(ValueError):
                validate_v6_write_dsn(bad)

    def test_connector_verifies_actual_identity_and_acl_before_returning(self):
        from nexus_adaptacao.v6_google_write_connection import connect_v6_write
        class Connection:
            autocommit = False
            closed = False
            legacy_access = False
            write_policy_mutable = False
            approval_privileges = ()
            def cursor(self): return self
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def execute(self, sql, params=()):
                if 'rolsuper' in sql:
                    self.row = (DATABASE, ROLE, ROLE, False, False, False, False)
                elif 'pg_auth_members' in sql: self.row = (False,)
                elif "nspname LIKE 'nexus_%'" in sql:
                    self.rows = ([('nexus_legacy',)] if self.legacy_access else
                                 [('nexus_v7_test',)] if self.approval_privileges else [])
                elif "'nexus_v7_test','CREATE'" in sql: self.row = (False,)
                elif 'FROM pg_namespace' in sql: self.row = (True, True, False)
                elif 'p.name' in sql:
                    self.rows = [(t, 'SELECT') for t in ('conversations', 'outbox', 'inbox', 'media_assets')]
                    self.rows += [(t, 'INSERT') for t in ('conversations', 'outbox', 'inbox')]
                    self.rows += [(t, 'UPDATE') for t in ('conversations', 'outbox')]
                    self.rows += [('medical_approvals', p) for p in self.approval_privileges]
                elif 'FROM pg_class' in sql:
                    mutable = '.policies' not in params[0] or self.write_policy_mutable
                    self.row = (True, True, mutable, mutable, False, False, False, False)
                else: raise AssertionError(sql)
            def fetchone(self): return self.row
            def fetchall(self): return self.rows
            def rollback(self): pass
            def close(self): self.closed = True
        dsn = f'postgresql://{ROLE}:synthetic@{HOST}/{DATABASE}'
        db = Connection()
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service', return_value=db):
            self.assertIs(connect_v6_write(dsn), db)
            for flag in ('legacy_access', 'write_policy_mutable'):
                db = Connection()
                setattr(db, flag, True)
                with patch('nexus_adaptacao.google_service_scram_pg.connect_service', return_value=db):
                    with self.assertRaises(ValueError): connect_v6_write(dsn)
                    self.assertTrue(db.closed)
            db = Connection()
            db.approval_privileges = ('SELECT',)
            with patch('nexus_adaptacao.google_service_scram_pg.connect_service', return_value=db):
                self.assertIs(connect_v6_write(dsn), db)
            db = Connection()
            db.approval_privileges = ('SELECT', 'UPDATE')
            with patch('nexus_adaptacao.google_service_scram_pg.connect_service', return_value=db):
                with self.assertRaises(ValueError): connect_v6_write(dsn)
                self.assertTrue(db.closed)

    def test_v6_factory_requires_its_dsn_before_io(self):
        from nexus_adaptacao.google_write_enrollment_runtime import build_write_enrollment_application
        with patch('socket.socket', side_effect=AssertionError('network forbidden')):
            with self.assertRaises(ValueError):
                build_write_enrollment_application({'NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED':'1'},
                    enabled=True, dsn_setting='NEXUS_V6_GOOGLE_WRITE_POSTGRES_DSN')

    def test_v6_factory_wires_only_v6_repositories_without_connecting(self):
        from nexus_adaptacao.google_write_enrollment_runtime import build_write_enrollment_application
        now = datetime(2026, 11, 16, tzinfo=timezone.utc)
        env = {'NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED':'1',
            'NEXUS_GOOGLE_ORIGIN':'https://nexus-agenda-login-teste.onrender.com',
            'NEXUS_GOOGLE_CLIENT_ID':'synthetic.apps.googleusercontent.com',
            'NEXUS_GOOGLE_CLIENT_SECRET':'synthetic-secret',
            'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'e'*32).decode(),
            'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'i'*32).decode(),
            'NEXUS_V6_GOOGLE_WRITE_POSTGRES_DSN':f'postgresql://{ROLE}:synthetic@{HOST}/{DATABASE}',
            'NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN':f'postgresql://nexus_pilot_runtime_v1:synthetic@{HOST}/{DATABASE}',
            'NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON':json.dumps([{
                'operator_id':'operator','clinic_id':'clinic','calendar_id':'calendar@example.invalid',
                'google_account':'synthetic-subject','professional_id':'professional',
                'unit_id':'unit','enrollment_reference':'v6-synthetic-enrollment'}])}
        app = build_write_enrollment_application(env, enabled=True,
            certificates={'synthetic-kid':'synthetic-certificate-not-used-xxxxxxxx'},
            certificates_valid_until=now+timedelta(minutes=5),clock=lambda:now,
            connect=lambda:self.fail('constructor connected'),
            dsn_setting='NEXUS_V6_GOOGLE_WRITE_POSTGRES_DSN')
        core = next(iter(app._cores.values()))
        for repo in (core._vault, core._intents, core._policy):
            self.assertEqual(repo._storage.name, 'v6-isolated-v1')
        from nexus_adaptacao.google_write_enrollment import GoogleWriteEnrollment
        core._policy._storage = storage_profile('legacy-v1')
        with self.assertRaisesRegex(ValueError, 'Matching WRITE storage'):
            GoogleWriteEnrollment(resolve_operator=core._resolve,policy_repository=core._policy,
                intent_store=core._intents,credential_vault=core._vault,client=core._client,
                identity_verifier=core._identity,flow_factory=core._flow,clock=core._clock,
                scope=core._scope,enrollment_reference=core._reference,enabled=True)


if __name__ == '__main__':
    unittest.main()
