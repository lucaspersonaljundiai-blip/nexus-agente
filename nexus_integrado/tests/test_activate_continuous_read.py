"""Synthetic transaction/crypto tests. Never connects to LAB or Google."""
from datetime import timedelta
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock
import warnings

from test_google_read_until_revoked import Keys, BINDING, INDEX, NOW
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, _digest

PATH = Path(__file__).resolve().parents[2] / 'private_maintenance' / 'activate_continuous_read.py'
SPEC = importlib.util.spec_from_file_location('activate_continuous_read', PATH)
activation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(activation)
SECRET = 'SYNTHETIC_SECRET_MUST_NOT_LEAVE'


class Connection:
    autocommit = False
    def __init__(self, row, *, custody_ok=True, cas_miss=False, bad_revision=False,
                 change_flags=False, commit_error=False, rollback_error=False):
        self.row = row
        self.custody_ok, self.cas_miss = custody_ok, cas_miss
        self.bad_revision, self.change_flags = bad_revision, change_flags
        self.commit_error, self.rollback_error = commit_error, rollback_error
        self.info = SimpleNamespace(transaction_status=SimpleNamespace(name='IDLE'))
        self.statements = []
        self.result = []
        self.commits = self.rollbacks = 0
    def cursor(self): return self
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        if sql in (activation.CUSTODY, activation.RENDER_CUSTODY):
            self.result = [(True,True,True,self.custody_ok,True,False,False,False)]
        elif sql.startswith(activation.SELECT):
            self.result = [] if self.row is None else [self.row]
        elif sql == activation.UPDATE:
            if self.cas_miss:
                self.result = []
                return
            revision = self.row[0] + (0 if self.bad_revision else 1)
            row = list(self.row)
            row[:3] = (revision, None, True)
            if self.change_flags: row[5] = True
            self.row = tuple(row)
            self.result = [(revision,)]
    def fetchone(self): return self.result.pop(0) if self.result else None
    def commit(self):
        self.commits += 1
        if self.commit_error: raise RuntimeError(SECRET)
    def rollback(self):
        self.rollbacks += 1
        if self.rollback_error: raise RuntimeError(SECRET)


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.cipher = EnvelopeCipher(Keys())
        locator = _digest(INDEX, 'calendar-read-policy-binding', list(BINDING.values()))
        payload = dict(BINDING,professional_id='synthetic-professional',unit_id='synthetic-unit',
                       calendar_timezone='America/Sao_Paulo')
        envelope = self.cipher.seal('calendar-read-policy', locator, json.dumps(payload).encode())
        self.row = (9, NOW-timedelta(minutes=1), False, True, True, False, False, *envelope, NOW)

    def run_case(self, con, execute=True):
        status = activation.activate(con, cipher=self.cipher, index_key=INDEX,
                                     binding=dict(BINDING), execute=execute)
        self.assertNotIn(SECRET, status)
        return status

    def test_inspection_is_read_only_without_update_or_commit(self):
        con = Connection(self.row)
        self.assertEqual(self.run_case(con, False), 'INSPECTED_EXPIRED_READY_FOR_REVIEW')
        self.assertEqual(con.statements[0][0], 'SET TRANSACTION READ ONLY')
        self.assertFalse(any(sql.startswith('UPDATE') for sql,_ in con.statements))
        self.assertEqual((con.commits,con.rollbacks),(0,1))

    def test_exact_one_update_preserves_envelope_and_flags(self):
        con = Connection(self.row)
        self.assertEqual(self.run_case(con), 'COMMITTED_CONTINUOUS_READ_ONLY')
        updates = [(s,p) for s,p in con.statements if s.startswith('UPDATE')]
        self.assertEqual(len(updates),1)
        self.assertEqual(updates[0][1][1:], (9,self.row[1],*self.row[7:10]))
        self.assertEqual(updates[0][0].split(' SET ')[1].split(' WHERE ')[0],
                         "valid_until='infinity'::timestamptz")
        self.assertEqual(con.row[3:10],self.row[3:10])
        self.assertEqual((con.commits,con.rollbacks),(1,0))

    def test_already_continuous_does_not_repeat_update(self):
        con = Connection((10,None,True,*self.row[3:]))
        self.assertEqual(self.run_case(con),'ALREADY_CONTINUOUS_NO_CHANGE')
        self.assertFalse(any(s.startswith('UPDATE') for s,_ in con.statements))

    def test_owner_custody_failure_blocks_before_policy_query(self):
        con = Connection(self.row,custody_ok=False)
        self.assertEqual(self.run_case(con),'BLOCKED: activation_rejected_no_commit')
        self.assertFalse(any(s.startswith(activation.SELECT) for s,_ in con.statements))
        self.assertEqual(con.commits,0)

    def test_missing_policy_and_each_denial_flag_block_update(self):
        rows = [None]
        for index in range(3,7):
            row = list(self.row); row[index] = not row[index]; rows.append(tuple(row))
        for row in rows:
            with self.subTest(row_present=row is not None):
                con=Connection(row)
                self.assertEqual(self.run_case(con),'BLOCKED: activation_rejected_no_commit')
                self.assertFalse(any(s.startswith('UPDATE') for s,_ in con.statements))

    def test_unexpired_policy_and_invalid_infinity_block(self):
        for expiry in (NOW+timedelta(hours=1),None):
            con=Connection((9,expiry,False,*self.row[3:]))
            self.assertEqual(self.run_case(con),'BLOCKED: activation_rejected_no_commit')
            self.assertEqual(con.commits,0)

    def test_ciphertext_tampering_blocks_update(self):
        row=list(self.row); row[9]=b'corrupt'
        con=Connection(tuple(row))
        self.assertEqual(self.run_case(con),'BLOCKED: activation_rejected_no_commit')
        self.assertFalse(any(s.startswith('UPDATE') for s,_ in con.statements))

    def test_cas_miss_and_readback_changes_roll_back(self):
        for kwargs in ({'cas_miss':True},{'bad_revision':True},{'change_flags':True}):
            con=Connection(self.row,**kwargs)
            self.assertEqual(self.run_case(con),'BLOCKED: activation_rejected_no_commit')
            self.assertEqual((con.commits,con.rollbacks),(0,1))

    def test_unknown_commit_never_rolls_back_or_retries(self):
        con=Connection(self.row,commit_error=True)
        self.assertEqual(self.run_case(con),'COMMIT_UNCERTAIN_DO_NOT_RETRY')
        self.assertEqual((con.commits,con.rollbacks),(1,0))
        self.assertEqual(sum(s.startswith('UPDATE') for s,_ in con.statements),1)

    def test_rollback_uncertain_is_not_reported_as_rollback(self):
        con=Connection(self.row,custody_ok=False,rollback_error=True)
        self.assertEqual(self.run_case(con),'ROLLBACK_UNCERTAIN_DO_NOT_RETRY')

    def test_foreign_transaction_and_autocommit_are_untouched(self):
        for autocommit,state in ((True,'IDLE'),(False,'INTRANS')):
            con=Connection(self.row);con.autocommit=autocommit
            con.info.transaction_status.name=state
            self.assertEqual(self.run_case(con),'BLOCKED: fresh_transaction_required')
            self.assertEqual((con.commits,con.rollbacks,len(con.statements)),(0,0,0))

    def test_render_login_mapping_keeps_exact_identity_and_runtime_denials(self):
        con = Connection(self.row)
        status = activation.activate(con, cipher=self.cipher, index_key=INDEX,
            binding=dict(BINDING), execute=True, render_shell=True)
        self.assertEqual(status, 'COMMITTED_CONTINUOUS_READ_ONLY')
        checks = [(s,p) for s,p in con.statements if s==activation.RENDER_CUSTODY]
        self.assertEqual(len(checks), 2)
        self.assertEqual(checks[0][1], (activation.DB, activation.SHELL_LOGIN,
            activation.SHELL_OWNER, *([activation.RUNTIME]*5)))
        self.assertIn("pg_has_role(session_user,current_user,'MEMBER')", checks[0][0])
        self.assertIn("pg_has_role(session_user,current_user,'SET')", checks[0][0])

    def test_each_render_custody_denial_prevents_any_policy_read_or_write(self):
        for index in range(8):
            con = Connection(self.row)
            original = con.execute
            def execute(sql, params=None):
                original(sql, params)
                if sql==activation.RENDER_CUSTODY:
                    flags=list(con.result[0]); flags[index]=not flags[index]
                    con.result=[tuple(flags)]
            con.execute=execute
            status = activation.activate(con, cipher=self.cipher, index_key=INDEX,
                binding=dict(BINDING), execute=True, render_shell=True)
            self.assertEqual(status,'BLOCKED: activation_rejected_no_commit')
            self.assertEqual(con.commits,0)
            self.assertFalse(any(s.startswith(activation.SELECT) or s==activation.UPDATE
                                 for s,p in con.statements))

    def test_getpass_fails_closed_if_echo_cannot_be_disabled(self):
        def warn(*args): warnings.warn('echo unavailable', activation.getpass.GetPassWarning)
        libc=Mock();libc.prctl.return_value=0
        with patch.dict(activation.os.environ,{'RENDER_GIT_COMMIT':activation.LIVE}), \
             patch.object(activation.resource,'setrlimit'), \
             patch.object(activation.resource,'getrlimit',return_value=(0,0)), \
             patch.object(activation.ctypes,'CDLL',return_value=libc), \
             patch.object(activation.signal,'signal'), patch.object(activation.signal,'alarm'), \
             patch.object(activation.getpass,'getpass',side_effect=warn):
            with self.assertRaises(activation.getpass.GetPassWarning): activation.shell_password()

    def test_wrong_live_commit_and_dump_failure_block_before_credential_prompt(self):
        with patch.dict(activation.os.environ,{'RENDER_GIT_COMMIT':'wrong'}), \
             patch.object(activation.getpass,'getpass') as prompt:
            with self.assertRaises(ValueError): activation.shell_password()
            prompt.assert_not_called()
        libc=Mock();libc.prctl.return_value=-1
        with patch.dict(activation.os.environ,{'RENDER_GIT_COMMIT':activation.LIVE}), \
             patch.object(activation.resource,'setrlimit'), \
             patch.object(activation.ctypes,'CDLL',return_value=libc), \
             patch.object(activation.getpass,'getpass') as prompt:
            with self.assertRaises(ValueError): activation.shell_password()
            prompt.assert_not_called()


if __name__=='__main__': unittest.main()
