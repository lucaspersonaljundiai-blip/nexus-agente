"""Synthetic close-only guard/transaction tests; no PostgreSQL or provider I/O.

Real AEAD fixtures test binding validation. The transaction model tests ordering,
rollback and result semantics; it is not an execution test of PostgreSQL DDL.
"""
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

from test_google_read_until_revoked import BINDING, INDEX, Keys, NOW
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, _digest, _json
from nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'private_maintenance'))
import close_expired_unknown as close

CLIENT = 'synthetic-client.apps.googleusercontent.com'
SECRET = 'SYNTHETIC_PRIVATE_EXCEPTION_MUST_NOT_LEAVE'
RECEIPT = 'd' * 64
IMPLEMENTATION = 'e' * 64


def binary(value):
    return '\\x' + value.hex()


def sealed(cipher, purpose, locator, payload):
    key, nonce, ciphertext = cipher.seal(purpose, locator, _json(payload))
    return dict(key_id=key, nonce=binary(nonce), ciphertext=binary(ciphertext))


def fixture(cipher):
    expired = (NOW - timedelta(hours=2)).isoformat()
    payload = dict(BINDING, professional_id='synthetic-professional',
                   unit_id='synthetic-unit', calendar_timezone='America/Sao_Paulo')
    ids = close.locators(BINDING, INDEX, payload)
    enrollment_reference = 'synthetic-enrollment'
    enrollment = _digest(INDEX, 'write-enrollment-metadata-v1', [enrollment_reference])
    reference = _digest(INDEX, 'write-credential-reference-v1', [ids['write'].hex(), enrollment.hex()])
    wp = {k: payload[k] for k in (*close.admin.KEYS, 'professional_id', 'unit_id')}
    wp.update(policy_ref='synthetic-policy', consent_ref='synthetic-consent', credential_ref=reference.hex())
    write_secret = dict(BINDING, access_token='w' * 40, refresh_token='v' * 40,
                        expires_at=expired, granted_scopes=list(WRITE_SCOPES),
                        enrollment_reference=enrollment_reference, oauth_client_id=CLIENT)
    read_secret = {k: BINDING[k] for k in ('clinic_id', 'calendar_id', 'google_account')}
    read_secret.update(access_token='a' * 40, refresh_token='r' * 40,
                       expires_at=expired, granted_scopes=list(close.read_refresh.SCOPES))
    principal = dict(issuer='https://accounts.google.com', subject=BINDING['google_account'],
                     operator_id=BINDING['operator_id'], clinic_id=BINDING['clinic_id'],
                     calendar_id=BINDING['calendar_id'], google_link_authorized=True)
    return {
        'fence': dict(group_id=binary(ids['read']), clinic_id=BINDING['clinic_id'],
                      run_id='synthetic-old-run', generation=4, state='UNKNOWN', lock_anchor=True,
                      owner_nonce='a' * 64, custodian_nonce='b' * 64, maintenance_until=expired,
                      authority_until=expired, refresh_ready_until=expired,
                      read_refresh_authorized=True, write_refresh_authorized=True),
        'approval': dict(group_id=binary(ids['read']), run_id='synthetic-old-run',
                         custodian_nonce='b' * 64, execution_claim_nonce='c' * 64,
                         execution_claimed_at=expired, read_binding_hash=binary(ids['read']),
                         write_binding_hash=binary(ids['write']), policy_binding_hash=binary(ids['write_policy']),
                         approved_until=expired, run_closes_at=expired, authority_valid_until=expired,
                         policy_ref='synthetic-policy', consent_ref='synthetic-consent'),
        'window': dict(clinic_id=BINDING['clinic_id'], active_run_id='synthetic-old-run', closes_at=expired),
        'history': [dict(clinic_id=BINDING['clinic_id'], run_id='synthetic-old-run', closes_at=expired)],
        'read_policy': dict(binding_hash=binary(ids['read_policy']), revision=9, valid_until='infinity',
                            read_authorized=True, clinic_consented=True, paused=False, revoked=False,
                            **sealed(cipher, 'calendar-read-policy', ids['read_policy'], payload)),
        'write_policy': dict(binding_hash=binary(ids['write_policy']), revision=7, valid_until=expired,
                             create_authorized=False, cancel_authorized=False, reschedule_authorized=False,
                             **sealed(cipher, 'google-write-policy-v1', ids['write_policy'], wp)),
        'read_token': dict(binding_hash=binary(ids['read']), created_at=expired,
                           **sealed(cipher, 'tokens', ids['read'], read_secret)),
        'write_credential': dict(binding_hash=binary(ids['write']), credential_ref=binary(reference),
                                 enrollment_hash=binary(enrollment),
                                 **sealed(cipher, 'google-write-credential-v1', ids['write'] + reference, write_secret)),
        'principal': dict(subject_hash=binary(ids['principal']), active=True,
                          **sealed(cipher, 'operator-principal', ids['principal'], principal)),
    }


class Connection:
    """Atomic synthetic storage, including transactional DDL rollback."""
    autocommit = False
    tables = {
        close.admin.TABLE: 'read_policy',
        'nexus_pilot_refresh_v1.fences': 'fence',
        'nexus_pilot_refresh_v1.private_approvals': 'approval',
        'public.nexus_family_pilot_window': 'window',
        'nexus_google_write_policy_v1.policies': 'write_policy',
        'nexus_oauth_v1.tokens': 'read_token',
        'nexus_google_write_oauth_v1.credentials': 'write_credential',
        'nexus_operator_v1.principals': 'principal',
    }

    def __init__(self, snapshot):
        self.original = deepcopy(snapshot)
        self.snapshot = deepcopy(snapshot)
        self.info = SimpleNamespace(transaction_status=SimpleNamespace(name='IDLE'))
        self.statements = []
        self.result = []
        self.pending = (True,) * 7
        self.audit_custody = (True,) * 10
        self.owner_custody = (True, True, True, True, True, False, False, False)
        self.commits = self.rollbacks = 0
        self.schema_exists = self.created_schema = False
        self.audit = None
        self.verification_row = None
        self.cas_miss = self.audit_error = self.commit_error = self.rollback_error = False
        self.corrupt_after = self.corrupt_audit = False

    def cursor(self): return self
    def __enter__(self): return self
    def __exit__(self, *args): return False

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        self.result = []
        if sql == close.admin.RENDER_CUSTODY:
            self.result = [self.owner_custody]
        elif sql.startswith('SELECT to_jsonb(t) FROM '):
            table = sql.split(' FROM ', 1)[1].split(' ', 1)[0]
            if table == 'public.nexus_family_pilot_window_history':
                self.result = [(deepcopy(row),) for row in self.snapshot['history']]
            else:
                self.result = [(deepcopy(self.snapshot[self.tables[table]]),)]
        elif sql == close.PENDING_CHECK:
            self.result = [self.pending]
        elif sql == 'SELECT clock_timestamp()':
            self.result = [(NOW,)]
        elif sql == 'SELECT to_regnamespace(%s)':
            self.result = [(1234 if self.schema_exists else None,)]
        elif sql == close.DDL[0]:
            self.created_schema = True
        elif sql == close.AUDIT_CUSTODY:
            self.result = [self.audit_custody]
        elif sql == close.CAS:
            if not self.cas_miss:
                assert params == (close.bytea(self.snapshot['fence']['group_id']), close.canonical(self.snapshot['fence']))
                self.snapshot['fence']['state'] = 'CLOSED'
                self.result = [(deepcopy(self.snapshot['fence']),)]
                if self.corrupt_after:
                    self.snapshot['approval']['execution_claim_nonce'] = 'f' * 64
        elif sql == close.INSERT:
            if self.audit_error:
                raise RuntimeError(SECRET)
            self.audit = (json.loads(params[7]), json.loads(params[8]), close.OUTCOME, False)
            self.result = [(params[0],)]
        elif sql.startswith('SELECT before_snapshot,after_snapshot,historical_outcome,operational FROM '):
            self.result = [self.audit if not self.corrupt_audit else (*self.audit[:3], True)]
        elif sql.startswith('SELECT before_snapshot,after_snapshot,before_sha256,after_sha256,'):
            self.result = [] if self.verification_row is None else [deepcopy(self.verification_row)]

    def fetchone(self): return self.result.pop(0) if self.result else None
    def fetchall(self):
        rows, self.result = self.result, []
        return rows

    def commit(self):
        self.commits += 1
        if self.commit_error: raise RuntimeError(SECRET)

    def rollback(self):
        self.rollbacks += 1
        if self.rollback_error: raise RuntimeError(SECRET)
        self.snapshot = deepcopy(self.original)
        self.created_schema = False
        self.audit = None


class CloseTests(unittest.TestCase):
    def setUp(self):
        self.cipher = EnvelopeCipher(Keys())
        self.snapshot = fixture(self.cipher)
        self.env = dict(RENDER_GIT_COMMIT=close.admin.LIVE, RENDER_SERVICE_ID=close.WEB,
                        NEXUS_GOOGLE_CLIENT_ID=CLIENT, NEXUS_OPERATOR_SUPERVISOR_ENABLED='1')
        self.observation = dict(source='authenticated_render_control_plane', observed_at=NOW.isoformat(),
                                web_service_id=close.WEB, worker_service_id=close.WORKER,
                                workspace_id=close.WORKSPACE, worker_status='suspended', web_commit=close.admin.LIVE,
                                web_refresh_enabled=False, web_cancel_enabled=False, web_reschedule_enabled=False,
                                web_supervisor_enabled=True, evidence_sha256='f' * 64)
        self.authorization = dict(action='CLOSE_EXPIRED_UNKNOWN_ONLY', source='current_user_instruction',
                                  approved_by='Lucas', instruction='Concluir a correção sem novos custos.')

    def run_case(self, conn=None, *, execute=True, **changes):
        conn = conn or Connection(self.snapshot)
        options = dict(cipher=self.cipher, index_key=INDEX, binding=dict(BINDING), env=self.env,
                       observation=self.observation, authorization=self.authorization,
                       implementation_sha256=IMPLEMENTATION, reconciliation_id=RECEIPT, execute=execute)
        options.update(changes)
        status = close.close_unknown(conn, **options)
        self.assertNotIn(SECRET, status)
        return status

    def assert_blocked(self, conn, **changes):
        self.assertTrue(self.run_case(conn, **changes).startswith('BLOCKED:'))
        self.assertEqual(conn.commits, 0)
        self.assertEqual(conn.snapshot, conn.original)
        self.assertFalse(conn.created_schema)
        self.assertIsNone(conn.audit)

    def test_inspection_default_is_read_only_without_external_evidence_ddl_or_mutation(self):
        conn = Connection(self.snapshot)
        status = self.run_case(conn, execute=False, observation=None, authorization=None,
                               implementation_sha256=None, reconciliation_id=None)
        self.assertEqual(status, 'INSPECTED_EXPIRED_UNKNOWN_NO_CHANGE')
        self.assertIn('READ ONLY', conn.statements[0][0])
        self.assertFalse(any(sql in (*close.DDL, *close.LOCKS, close.CAS, close.INSERT) for sql, _ in conn.statements))
        self.assertEqual((conn.commits, conn.rollbacks), (0, 1))

    def test_success_preserves_every_field_and_expired_nonnull_readiness(self):
        conn = Connection(self.snapshot)
        self.assertEqual(self.run_case(conn), 'COMMITTED_CLOSE_ONLY_READBACK_REQUIRED')
        expected = deepcopy(self.snapshot)
        expected['fence']['state'] = 'CLOSED'
        self.assertEqual(conn.snapshot, expected)
        self.assertEqual(conn.audit, (self.snapshot, expected, 'INDETERMINATE_NOT_REPLAYED', False))
        self.assertIsNotNone(conn.snapshot['fence']['refresh_ready_until'])
        self.assertEqual((conn.commits, conn.rollbacks), (1, 0))
        statements = [sql for sql, _ in conn.statements]
        self.assertLess(statements.index(close.LOCKS[0]), statements.index(close.DDL[0]))
        self.assertLess(statements.index(close.AUDIT_CUSTODY), statements.index(close.CAS))
        self.assertLess(statements.index(close.CAS), statements.index(close.INSERT))
        audit_params = next(params for sql, params in conn.statements if sql == close.INSERT)
        self.assertEqual(json.loads(audit_params[4]), self.authorization)
        self.assertEqual(audit_params[9:], (close.digest(self.snapshot), close.digest(expected)))

    def test_all_nonunknown_states_and_live_deadlines_block(self):
        cases = [('fence', 'state', state) for state in ('RUNNING','DRAINING','DRAINED','REFRESHING','CLOSED')]
        future = (NOW + timedelta(seconds=1)).isoformat()
        cases += [('fence', field, future) for field in ('maintenance_until','authority_until','refresh_ready_until')]
        cases += [('approval', field, future) for field in ('approved_until','run_closes_at','authority_valid_until','execution_claimed_at')]
        cases += [('window','closes_at',future), ('write_policy','valid_until',future)]
        for area, key, value in cases:
            with self.subTest(area=area, key=key, value=value):
                data = deepcopy(self.snapshot); data[area][key] = value
                self.assert_blocked(Connection(data))

    def test_expired_access_is_allowed_but_foreign_binding_cipher_and_claim_are_not(self):
        for area, key, value in (
            ('fence','group_id',binary(b'z' * 32)), ('fence','generation',True),
            ('approval','execution_claim_nonce',None), ('approval','custodian_nonce','f' * 64),
            ('approval','write_binding_hash',binary(b'z' * 32)),
            ('read_policy','revoked',True), ('read_policy','valid_until',NOW.isoformat()),
            ('write_policy','create_authorized',True), ('fence','read_refresh_authorized',1),
            ('read_token','ciphertext',binary(b'tampered')),
            ('write_credential','ciphertext',binary(b'tampered')),
            ('principal','active',False), ('principal','subject_hash',binary(b'z' * 32))):
            with self.subTest(area=area,key=key):
                data = deepcopy(self.snapshot); data[area][key] = value
                self.assert_blocked(Connection(data))
        self.assert_blocked(Connection(self.snapshot), env=dict(self.env, NEXUS_GOOGLE_CLIENT_ID='foreign.apps.googleusercontent.com'))

    def test_expired_historical_authorization_bits_are_preserved_without_reopening(self):
        data = deepcopy(self.snapshot)
        data['fence']['read_refresh_authorized'] = False
        data['fence']['write_refresh_authorized'] = False
        data['write_policy']['cancel_authorized'] = True
        data['write_policy']['reschedule_authorized'] = True
        conn = Connection(data)
        self.assertEqual(self.run_case(conn),'COMMITTED_CLOSE_ONLY_READBACK_REQUIRED')
        expected = deepcopy(data); expected['fence']['state'] = 'CLOSED'
        self.assertEqual(conn.snapshot,expected)

    def test_each_pending_operation_lock_journal_or_hold_blocks_before_ddl(self):
        for index in range(7):
            conn = Connection(self.snapshot)
            pending = list(conn.pending); pending[index] = False; conn.pending = tuple(pending)
            self.assert_blocked(conn)
            self.assertFalse(any(sql in close.DDL for sql, _ in conn.statements))

    def test_external_evidence_must_be_fresh_exact_and_truthful_about_enabled_supervisor(self):
        cases = [('worker_status','running'), ('web_commit','foreign'), ('web_service_id',close.WORKER),
                 ('workspace_id','foreign'), ('web_refresh_enabled',True), ('web_cancel_enabled',True),
                 ('web_reschedule_enabled',True), ('web_supervisor_enabled',False),
                 ('observed_at',(NOW - timedelta(seconds=60)).isoformat()),
                 ('observed_at',(NOW + timedelta(seconds=1)).isoformat())]
        for key,value in cases:
            with self.subTest(key=key,value=value):
                self.assert_blocked(Connection(self.snapshot), observation=dict(self.observation, **{key:value}))
        for flag in close.FLAG_KEYS:
            self.assert_blocked(Connection(self.snapshot), env=dict(self.env, **{flag:'1'}))

    def test_new_instruction_cannot_impersonate_historical_approval_or_reuse_old_nonce(self):
        for key,value in [('source','historical_approval'), ('action','ACTIVATE_SUCCESSOR_AND_START'),
                          ('approved_by','foreign'), ('instruction','')]:
            self.assert_blocked(Connection(self.snapshot), authorization=dict(self.authorization, **{key:value}))
        for receipt in ('a' * 64, 'b' * 64, 'c' * 64, 'short'):
            self.assert_blocked(Connection(self.snapshot), reconciliation_id=receipt)

    def test_existing_schema_or_any_audit_acl_denial_prevents_fence_change(self):
        conn = Connection(self.snapshot); conn.schema_exists = True
        self.assert_blocked(conn)
        self.assertFalse(any(sql in close.DDL for sql, _ in conn.statements))
        for index in range(10):
            conn = Connection(self.snapshot)
            values = list(conn.audit_custody); values[index] = False; conn.audit_custody = tuple(values)
            self.assert_blocked(conn)
            self.assertFalse(any(sql == close.CAS for sql, _ in conn.statements))

    def test_cas_miss_changed_preimage_audit_failure_or_bad_receipt_rolls_back_all(self):
        for fault in ('cas_miss','corrupt_after','audit_error','corrupt_audit'):
            with self.subTest(fault=fault):
                conn = Connection(self.snapshot); setattr(conn,fault,True)
                self.assert_blocked(conn)
                self.assertEqual(conn.rollbacks,1)

    def test_commit_uncertainty_never_retries_or_claims_rollback(self):
        conn = Connection(self.snapshot); conn.commit_error = True
        self.assertEqual(self.run_case(conn), 'COMMIT_UNCERTAIN_DO_NOT_RETRY')
        self.assertEqual((conn.commits, conn.rollbacks), (1,0))
        self.assertEqual(sum(sql == close.CAS for sql,_ in conn.statements),1)
        self.assertEqual(sum(sql == close.INSERT for sql,_ in conn.statements),1)

    def test_foreign_transaction_is_untouched(self):
        for autocommit,state in ((True,'IDLE'),(False,'INTRANS')):
            conn = Connection(self.snapshot); conn.autocommit = autocommit
            conn.info.transaction_status.name = state
            self.assertEqual(self.run_case(conn), 'BLOCKED: fresh_transaction_required')
            self.assertEqual((conn.commits,conn.rollbacks,conn.statements),(0,0,[]))

    def verification_connection(self):
        before = deepcopy(self.snapshot)
        after = dict(before, fence=dict(before['fence'], state='CLOSED'))
        conn = Connection(after)
        conn.verification_row = (before,after,close.digest(before),close.digest(after),
                                 close.OUTCOME,False,'CLOSE_EXPIRED_UNKNOWN_ONLY')
        return conn

    def verify(self, conn):
        result = close.verify_close(conn,cipher=self.cipher,index_key=INDEX,binding=dict(BINDING),
                                    env=self.env,reconciliation_id=RECEIPT)
        self.assertNotIn(SECRET,result)
        return result

    def test_independent_readback_is_read_only_and_reports_not_operational(self):
        conn = self.verification_connection()
        self.assertEqual(self.verify(conn),'VERIFIED_CLOSE_ONLY_NOT_OPERATIONAL')
        self.assertEqual((conn.commits,conn.rollbacks),(0,1))
        self.assertIn('READ ONLY',conn.statements[0][0])
        self.assertFalse(any(sql in (*close.DDL,*close.LOCKS,close.CAS,close.INSERT)
                             for sql,_ in conn.statements))

    def test_readback_rejects_altered_receipt_preimage_pending_operation_or_changed_row(self):
        for index,value in ((2,'0'*64),(4,'PROVIDER_SUCCEEDED'),(5,True),(6,'START')):
            conn = self.verification_connection()
            row = list(conn.verification_row); row[index] = value; conn.verification_row = tuple(row)
            self.assertEqual(self.verify(conn),'BLOCKED: independent_close_readback_rejected')
        conn = self.verification_connection(); conn.pending = (False,True,True,True,True,True,True)
        self.assertEqual(self.verify(conn),'BLOCKED: independent_close_readback_rejected')
        conn = self.verification_connection(); conn.snapshot['read_token']['ciphertext'] = binary(b'changed')
        self.assertEqual(self.verify(conn),'BLOCKED: independent_close_readback_rejected')

    def test_readback_never_rolls_back_an_existing_caller_transaction(self):
        conn = self.verification_connection(); conn.info.transaction_status.name = 'INTRANS'
        self.assertEqual(self.verify(conn),'BLOCKED: fresh_transaction_required')
        self.assertEqual((conn.commits,conn.rollbacks,conn.statements),(0,0,[]))


if __name__ == '__main__': unittest.main()
