"""PG18 real fence + restricted child process; virtual finite-loop clock.

Synthetic administrative rows and credential metadata; no provider, real session,
actual supervisor booking host or connected database is asserted by these cases.
"""
import json,unittest,subprocess,sys
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
import rehearse_private_approval_structure as private
from rehearse_short_custody_structure import ShortStructure
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence,FenceUnavailable
from finite_refresh import FiniteRefreshApproval
from maintenance import Credential
from fenced_maintenance import run_finite
acl=private.acl
class Clock:
    def __init__(self,now):self.now=now
    def __call__(self):return self.now
    def sleep(self,s):self.now+=timedelta(seconds=s)
class ShortGateProcess(unittest.TestCase):
    def setUp(self):
        fixture=ShortStructure();fixture.setUp();self.assertEqual(fixture.apply().returncode,0)
        text=(private.HERE/'activation/CURRENT_TARGET_ACL_RLS_REVIEW_ONLY.sql').read_text().replace("'nexus_whatsapp_inbox_teste'","'nexus_test'").replace("'nexus_inbox_teste'","'fixture_private_owner'").replace('AND (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid())',f"AND current_setting('server_version_num')::int={acl.FIXTURE_VERSION}").replace("AND :'approved_clinic_id'='nexus-piloto'","AND :'approved_clinic_id'='clinic'")
        index=text.rfind('ROLLBACK;');self.assertGreater(index,0)
        result=private.execute(text[:index]+'COMMIT;'+text[index+len('ROLLBACK;'):],variables=True);self.assertEqual(result.returncode,0,result.stderr)
        with acl.owner() as c:
            self.now=c.execute('SELECT clock_timestamp()').fetchone()[0];self.opens=self.now+timedelta(seconds=2);self.closes=self.opens+timedelta(minutes=5)
            acl.insert(c,'public.nexus_family_pilot_window_history',dict(run_id=acl.RUN,clinic_id=acl.CLINIC,opens_at=self.opens,closes_at=self.closes,duration_seconds=300,source_created_at=self.now,previous_run_id=None,actor_id='fixture',approval_id='fixture',reason='fixture only',recorded_at=self.now))
            acl.insert(c,'public.nexus_family_pilot_window',dict(clinic_id=acl.CLINIC,opens_at=self.opens,closes_at=self.closes,duration_seconds=300,active_run_id=acl.RUN))
            acl.insert(c,'nexus_pilot_refresh_v1.fences',dict(group_id=acl.GROUP,clinic_id=acl.CLINIC,run_id=acl.RUN,generation=1,state='RUNNING',authority_until=self.closes,read_refresh_authorized=True,write_refresh_authorized=True))
        self.gate=PostgresPilotRefreshFence(connect=acl.owner,group_id=acl.GROUP,clinic_id=acl.CLINIC,run_id=acl.RUN,principal=acl.OWNER,mode='maintenance',enabled=True)
    def approval(self,owner):
        return FiniteRefreshApproval('fixture',acl.GROUP,acl.RUN,owner,'b'*64,b'p'*32,acl.GROUP,b'w'*32,self.now,self.closes,self.closes,self.opens,True,True,duration_seconds=300)
    def verify(self,cur,a):
        cur.execute('SELECT opens_at,closes_at,duration_seconds,active_run_id FROM public.nexus_family_pilot_window WHERE clinic_id=%s',(acl.CLINIC,))
        return cur.fetchone()==(a.run_opens_at,a.run_closes_at,300,a.run_id)
    def test_real_heartbeat_and_restricted_subprocess_operation(self):
        clock=Clock(self.now)
        def inspect(a):return {k:Credential((k,'fixture'),self.closes+timedelta(minutes=10),True) for k in ('read','write')}
        with patch('fenced_maintenance.run_once') as refresh:
            r=run_finite(gate=self.gate,approval_factory=self.approval,ports_factory=lambda *a:None,live_check=lambda *a:None,verify_current=self.verify,inspect_credentials=inspect,custodian_nonce='b'*64,deadline=self.closes,clock=clock,sleep=clock.sleep,enabled=True)
            refresh.assert_not_called()
        self.assertEqual(r['status'],'FINITE_RUN_ENDED');self.assertGreater(r['heartbeats'],0)
        code="import sys,json;sys.path.insert(0,"+repr(str(private.ROOT/'scripts'))+");import rehearse_private_approval_structure as p;from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence;g=PostgresPilotRefreshFence(connect=p.acl.runtime,group_id=p.acl.GROUP,clinic_id=p.acl.CLINIC,run_id=p.acl.RUN,principal=p.acl.ROLE,enabled=True)\nwith g.operation(kind='request'):\n with p.acl.runtime() as c:assert c.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.operations').fetchone()==(1,)\nprint('RESTRICTED_CHILD_OPERATION_COMPLETED')"
        child=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,timeout=15)
        self.assertEqual(child.returncode,0,child.stderr);self.assertIn('RESTRICTED_CHILD_OPERATION_COMPLETED',child.stdout)
        with acl.owner() as c:self.assertEqual(c.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.operations').fetchone(),(0,))
    def test_failed_authority_does_not_establish_readiness(self):
        with self.assertRaises(FenceUnavailable):self.gate.attest_ready('b'*64,lambda cur:False)
        with acl.owner() as c:self.assertEqual(c.execute('SELECT refresh_ready_until,custodian_nonce FROM nexus_pilot_refresh_v1.fences').fetchone(),(None,None))
    def test_other_custodian_cannot_take_over(self):
        self.gate.attest_ready('b'*64,lambda cur:True)
        with self.assertRaises(FenceUnavailable):self.gate.attest_ready('c'*64,lambda cur:True)
        with acl.owner() as c:self.assertEqual(c.execute('SELECT custodian_nonce FROM nexus_pilot_refresh_v1.fences').fetchone(),('b'*64,))
    def test_runtime_cannot_attest_or_read_private_approvals(self):
        gate=acl.gate()
        with self.assertRaises(FenceUnavailable):gate.attest_ready('b'*64,lambda cur:True)
        with self.assertRaises(private.psycopg.errors.InsufficientPrivilege),acl.runtime() as c:c.execute('SELECT * FROM nexus_pilot_refresh_v1.private_approvals')
    def test_closed_fence_denies_new_operation(self):
        self.gate.attest_ready('b'*64,lambda cur:True)
        with acl.owner() as c:c.execute("UPDATE nexus_pilot_refresh_v1.fences SET state='CLOSED',owner_nonce=%s,maintenance_until=clock_timestamp()",('b'*64,))
        with self.assertRaises(FenceUnavailable):
            with acl.gate().operation(kind='request'):self.fail('Closed gate admitted operation')

def run():
    from rehearse_current_runtime_acl import replay
    receipt=json.loads((private.ROOT/'docs/evidence/integrated-runtime-acl-audit-20261114.json').read_text())
    with patch.object(acl,'baseline',lambda:replay(acl,receipt['relations'],{})):
        r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ShortGateProcess))
    print('SHORT_GATE_PROCESS_RESULT '+json.dumps(dict(tests=r.testsRun,failures=len(r.failures),errors=len(r.errors),connected_execution=False)))
    return 0 if r.wasSuccessful() else 1
