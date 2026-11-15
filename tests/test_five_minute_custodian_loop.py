"""Virtual clock and fake gate; executes real finite loop, no network/thread."""
import sys,unittest
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/'private_maintenance'),str(root/'private_maintenance/supplied'),str(root/'nexus_integrado')]
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from finite_refresh import FiniteRefreshApproval
from maintenance import Credential
import fenced_maintenance as maintenance

class Clock:
    def __init__(self):self.now=datetime(2030,1,1,12,tzinfo=timezone.utc);self.steps=0
    def __call__(self):return self.now
    def sleep(self,seconds):self.steps+=1;self.now+=timedelta(seconds=seconds)
class Gate:
    def __init__(self,clock,opens,closes):self.clock=clock;self.opens=opens;self.closes=closes;self.attestations=0
    def snapshot(self):return dict(group_id=b'g'*32,run_id='fixture',closes_at=self.closes,opens_at=self.opens,database_now=self.clock(),authority_until=self.closes,state='RUNNING',custodian_nonce=None)
    def attest_ready(self,nonce,verify):
        if verify(None) is not True:raise PermissionError()
        self.attestations+=1
class FiniteLoop(unittest.TestCase):
    def setup_case(self,duration=300):
        clock=Clock();opens=clock()+timedelta(seconds=1);closes=opens+timedelta(seconds=duration);gate=Gate(clock,opens,closes)
        valid_from=clock.now-timedelta(seconds=1)
        def approval(owner):return FiniteRefreshApproval('fixture',b'g'*32,'fixture',owner,'b'*64,b'p'*32,b'g'*32,b'w'*32,valid_from,closes,closes,opens,True,True,duration_seconds=duration)
        def inspect(a):return {k:Credential((k,'fixture'),closes+timedelta(minutes=10),True) for k in ('read','write')}
        args=dict(gate=gate,approval_factory=approval,ports_factory=lambda *a:None,live_check=lambda *a:None,verify_current=lambda *a:True,inspect_credentials=inspect,custodian_nonce='b'*64,deadline=closes,clock=clock,sleep=clock.sleep,enabled=True)
        return clock,gate,args
    def test_five_minutes_finishes_without_refresh_or_wall_clock_wait(self):
        clock,gate,args=self.setup_case()
        with patch.object(maintenance,'run_once') as refresh:r=maintenance.run_finite(**args);refresh.assert_not_called()
        self.assertEqual(r['status'],'FINITE_RUN_ENDED');self.assertEqual(r['cycles'],0);self.assertGreater(gate.attestations,0);self.assertEqual(clock(),args['deadline'])
    def test_two_hour_profile_still_finishes(self):
        c,g,a=self.setup_case(7200)
        self.assertEqual(maintenance.run_finite(**a)['status'],'FINITE_RUN_ENDED')
    def test_clock_rollback_stops_without_retry(self):
        c,g,a=self.setup_case();a['sleep']=lambda seconds:setattr(c,'now',c.now-timedelta(seconds=1))
        self.assertEqual(maintenance.run_finite(**a)['status'],'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(g.attestations,1)
    def test_gate_window_mismatch_stops_before_readiness(self):
        c,g,a=self.setup_case();g.opens-=timedelta(hours=2)
        self.assertEqual(maintenance.run_finite(**a)['status'],'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(g.attestations,0)
    def test_unknown_refresh_not_repeated(self):
        c,g,a=self.setup_case();a['inspect_credentials']=lambda approval:{k:Credential((k,'fixture'),c()+timedelta(seconds=120),True) for k in ('read','write')}
        with patch.object(maintenance,'run_once',return_value={'status':'UNKNOWN'}) as refresh:r=maintenance.run_finite(**a)
        self.assertEqual(r['status'],'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(refresh.call_count,1)
    def test_failed_authority_never_attests_ready(self):
        c,g,a=self.setup_case();a['verify_current']=lambda *a:False
        self.assertEqual(maintenance.run_finite(**a)['status'],'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(g.attestations,0)
if __name__=='__main__':unittest.main()
