"""Offline full-row policy and change-journal guard contracts; no provider/DB."""
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch,Mock
from maintenance import cas_statement, _transition, COLUMNS
from test_maintenance import FakePorts
from test_fenced_refresh import approval
from test_adapters import TransactionStatus
from fenced_maintenance import FencedLiveChecks


class ChangesMaintenance(unittest.TestCase):
    def test_separate_flags_cas_predicates_and_returning_never_set(self):
        p=replace(FakePorts().policy,cancel_authorized=False,reschedule_authorized=True)
        sql,args=cas_statement(p,enable=False)
        self.assertEqual(args[-2:],(False,True))
        self.assertIn('cancel_authorized=%s AND reschedule_authorized=%s',sql)
        self.assertTrue(sql.endswith('cancel_authorized,reschedule_authorized'))
        self.assertEqual(sql.split(' WHERE ')[0],'UPDATE nexus_google_write_policy_v1.policies SET create_authorized=%s')
        changed=replace(p,revision=p.revision+1,create_authorized=False)
        _transition(p,changed,False)
        with self.assertRaises(ValueError):_transition(p,replace(changed,cancel_authorized=True),False)
    def test_legacy_unchanged_and_partial_flags_denied(self):
        p=FakePorts().policy
        self.assertEqual(p.columns(),COLUMNS)
        for flags in ((True,None),(None,False),(1,False)):
            with self.assertRaises(ValueError):cas_statement(replace(p,cancel_authorized=flags[0],reschedule_authorized=flags[1]),enable=False)
    def test_change_states_pending_holds_and_custody_failclosed(self):
        now=FakePorts().time
        class Conn:
            autocommit=False;closed=False
            info=SimpleNamespace(transaction_status=TransactionStatus.IDLE)
            def cursor(self):return self
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def execute(self,sql,args=()):self.sql=sql;self.calls.append((sql,args))
            def fetchone(self):
                if self.sql=='SELECT clock_timestamp()':return (now,)
                if self.sql.startswith('SELECT current_user'):return (True,True)
                if 'relowner' in self.sql:return (True,)
                if 'morpheus_changes_v1.operations WHERE' in self.sql:return (self.state in ('applied','conflict','rejected'),)
                if 'morpheus_changes_v1.bookings WHERE' in self.sql:return (self.pending is None,)
                return (True,)
            def rollback(self):pass
            def close(self):self.closed=True
        for state,pending,allowed in [('applied',None,True),('rejected',None,True),('conflict',None,True),('claimed','op',False),('unknown','op',False),('applied','op',False),(None,None,False)]:
            with self.subTest(state=state,pending=pending):
                conn=Conn();conn.calls=[];conn.state=state;conn.pending=pending
                check=FencedLiveChecks(connect=lambda:conn,clinic_id='clinic',private_user='owner',binding_check=lambda c,a:None,changes_enabled=True,professional_id='professional')
                if allowed:
                    with patch('nexus_adaptacao.pilot_occupancy_projection_v3.read_occupancy_v3_in_transaction',return_value=()):check(approval(now))
                else:
                    with self.assertRaises(PermissionError):check(approval(now))
                self.assertTrue(conn.closed)
                self.assertTrue(all(sql.startswith('SELECT ') for sql,_ in conn.calls))
                self.assertEqual((conn.state,conn.pending),(state,pending))
                self.assertTrue(any('operations WHERE clinic=%s' in sql for sql,_ in conn.calls))

    def test_actual_projection_accepts_terminal_move_and_rejects_corrupt_lineage(self):
        import test_family_reschedule_integration_v3 as fixture
        from nexus_adaptacao.pilot_occupancy_projection_v3 import ProjectionV3Rejected
        f=fixture.RescheduleTests();f.setUp();self.addCleanup(f.doCleanups)
        f.test_first_move_commits_new_hold_and_reuses_outbox()
        original=fixture.Cursor(f.f)
        class Cursor:
            def __getattr__(self,name):return getattr(original,name)
            def execute(self,sql,args=()):
                self.override=False
                if 'relowner' in sql or sql.startswith('SELECT NOT EXISTS'):
                    self.override=True;self.result=(True,)
                else:original.execute(sql,args)
            def fetchone(self):return self.result if self.override else original.fetchone()
            def fetchall(self):return original.fetchall()
        check=FencedLiveChecks(connect=lambda:None,clinic_id='clinic',private_user='owner',
            binding_check=lambda c,a:None,changes_enabled=True,professional_id='professional')
        check.inspect_journals(Cursor())
        # No parser stub: exact real projection detects broken terminal evidence.
        f.f.book['occupancy_digest']='corrupt'
        with self.assertRaises(ProjectionV3Rejected):check.inspect_journals(Cursor())

    def test_actual_custody_requires_changes_profile_for_expanded_schema_even_flags_false(self):
        import common
        columns={
            ('nexus_google_write_oauth_v1','credentials'):('binding_hash','credential_ref','enrollment_hash','key_id','nonce','ciphertext'),
            ('nexus_google_write_oauth_v1','credential_locks'):('binding_hash','owner_hash'),
            ('nexus_operator_v1','principals'):('subject_hash','clinic_hash','active','key_id','nonce','ciphertext'),
            ('nexus_google_write_policy_v1','policies'):('binding_hash','revision','valid_until','write_enrollment_authorized','clinic_write_consented','create_authorized','refresh_authorized','paused','revoked','key_id','nonce','ciphertext','cancel_authorized','reschedule_authorized')}
        class Cursor:
            def execute(self,sql,args=()):self.sql,self.args=sql,args
            def fetchone(self):
                if self.sql.startswith('SELECT current_database'):return (True,)*6
                table=self.args[-1]
                return (1,'tableacl','schemaacl',True,False,table=='credential_locks',False,False,False,False)
            def fetchall(self):
                if 'c.relname,c.relowner' in self.sql:
                    return [('credential_locks',1,'acl','schema',True,True,'columns'),('credentials',1,'acl','schema',True,True,'columns')]
                schema,table=self.args[-2:]
                return [(name,None,True,table!='policies',table=='principals' and name=='key_id',False,False) for name in columns[(schema,table)]]
        # Exact production custody check, not a mocked authorizer. Additional
        # columns are rejected even if all operation grants happen to be FALSE.
        with self.assertRaises(Exception):common.custody(Cursor(),'private',changes_enabled=False)
        self.assertIsNotNone(common.custody(Cursor(),'private',changes_enabled=True))
        from fenced_maintenance import run_finite
        from datetime import timedelta
        gate=Mock();now=FakePorts().time
        def source(owner):
            common.custody(Cursor(),'private',changes_enabled=False)
            raise AssertionError('Schema mismatch must deny before approval')
        result=run_finite(gate=gate,approval_factory=source,ports_factory=Mock(),
            live_check=Mock(),verify_current=Mock(),inspect_credentials=Mock(),
            custodian_nonce='c'*64,deadline=now+timedelta(hours=2),
            clock=lambda:now,sleep=Mock(),enabled=True)
        self.assertEqual(result['status'],'RECONCILIATION_REQUIRED_NO_RETRY')
        gate.attest_ready.assert_not_called();gate.pause.assert_not_called()


if __name__=='__main__':unittest.main()
