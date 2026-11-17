import base64
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch
from scripts.v6_write_enrollment_policy_once import enrollment_payload, provision_once, REFERENCE
from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(operator_id='operator', clinic_id='clinic', calendar_id='test@example.invalid',
            google_account='subject', professional_id='professional', unit_id='unit', enrollment_reference='enrollment')
        self.env = {'NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON':json.dumps([self.row]),
            'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'e'*32).decode(),
            'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'i'*32).decode()}

    def test_no_approval_does_not_read_keys_or_connect(self):
        self.assertEqual(provision_once(lambda:self.fail('connect'), {}, approved=False), 'DENIED_NO_APPROVAL')

    def test_payload_is_v6_only_and_reference_matches_real_vault(self):
        from nexus_integrado.nexus_adaptacao.google_oauth_backend_http import OperatorContext
        from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
        class Keys:
            def active(self): return 'render-v1', b'e'*32
            def get(self, key_id): return b'e'*32
        cipher = EnvelopeCipher(Keys())
        locator, envelope = enrollment_payload(self.env)
        data = json.loads(cipher.open('nexus-v6:google-write-policy-v1', locator, envelope))
        with self.assertRaises(Exception): cipher.open('google-write-policy-v1', locator, envelope)
        now = datetime.now(timezone.utc)
        ctx = OperatorContext('s'*48, 'operator', 'clinic', 'test@example.invalid',
                              'subject', 'c'*48, now+timedelta(hours=1))
        vault = PostgresWriteCredentialVault(lambda:self.fail('connect'), cipher,
            index_key=b'i'*32, clock=lambda:now, storage_profile='v6-isolated-v1')
        self.assertEqual(data['credential_ref'], vault.preview_credential_reference(ctx, enrollment_reference='enrollment'))
        self.assertEqual(data['policy_ref'], REFERENCE)

    def test_ambiguous_or_malformed_config_denied_before_connect(self):
        for value in ('[]', json.dumps([self.row, self.row]), json.dumps([self.row | {'extra':'bad'}])):
            self.env['NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON'] = value
            self.assertEqual(provision_once(lambda:self.fail('connect'), self.env, approved=True), 'DENIED_OR_ROLLED_BACK')

    def connection(self):
        class DB:
            autocommit = False
            committed = False
            rolled_back = False
            occupied = False
            fail_commit = False
            calls = []
            def cursor(self): return self
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def execute(self, sql, params=()):
                self.calls.append(sql)
                if sql.startswith('SELECT current_database'): self.row = (True, True, True)
                elif sql.startswith('LOCK TABLE'): pass
                elif sql.startswith('SELECT (SELECT count'):
                    self.row = (int(self.occupied),0,0,0,datetime(2026,11,17,tzinfo=timezone.utc))
                elif sql.startswith('INSERT INTO nexus_v6_google_write_policy_v1.policies'):
                    self.row = (1,params[1],False,False,False,False)
                else: raise AssertionError(sql)
            def fetchone(self): return self.row
            def commit(self):
                self.committed = True
                if self.fail_commit: raise RuntimeError('synthetic unknown')
            def rollback(self): self.rolled_back = True
            def close(self): pass
        return DB()

    def test_insert_enrollment_only_and_no_legacy_mutation(self):
        db = self.connection()
        self.assertEqual(provision_once(lambda:db, self.env, approved=True), 'V6_ENROLLMENT_ONLY_POLICY_COMMIT_ACK')
        self.assertTrue(db.committed)
        self.assertFalse(any('nexus_google_write_' in sql or 'UPDATE ' in sql or 'DELETE ' in sql for sql in db.calls))

    def test_existing_policy_is_never_overwritten(self):
        db = self.connection(); db.occupied = True
        self.assertEqual(provision_once(lambda:db, self.env, approved=True), 'DENIED_OR_ROLLED_BACK')
        self.assertFalse(db.committed)

    def test_commit_unknown_is_distinct_and_not_retried(self):
        db = self.connection(); db.fail_commit = True
        self.assertEqual(provision_once(lambda:db, self.env, approved=True), 'UNKNOWN_NO_RETRY')


if __name__ == '__main__': unittest.main()
