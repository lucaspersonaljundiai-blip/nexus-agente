"""Finite refresh + actual private package integration. All SQL/transport fake."""
import json
import threading
import unittest
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock,patch
import test_maintenance as core_fixture
import test_adapters as adapter_fixture
import test_write_renewal as write_fixture
import test_read_renewal as read_fixture
import renew_write_once as write
import renew_read_once as read
import common
from maintenance import maintain
from finite_refresh import FiniteRefreshApproval
from fenced_maintenance import FencedMaintenanceGuard,run_once
from private_ports import PrivateMaintenancePorts
from policy_adapter import PolicyAdapter


def approval(now,**kw):
    values=dict(reference='independently-approved-fixture',group_id=b'r'*32,run_id='run-fixture',owner_nonce='a'*64,custodian_nonce='c'*64,
        policy_binding_hash=b'b'*32,read_binding_hash=b'r'*32,write_binding_hash=b'w'*32,
        valid_from=now-timedelta(seconds=1),until=now+timedelta(minutes=30),run_closes_at=now+timedelta(hours=2),run_opens_at=now,
        read_authorized=True,write_authorized=True)
    values.update(kw);return FiniteRefreshApproval(**values)


class EarlyRefreshTests(unittest.TestCase):
    def setUp(self):
        self.guard=patch('socket.socket',side_effect=AssertionError('network forbidden'));self.guard.start();self.addCleanup(self.guard.stop)
    def test_actual_core_default_unchanged_and_optin_at180(self):
        p=core_fixture.FakePorts()
        p.credentials={k:replace(c,expires_at=p.time+timedelta(seconds=180)) for k,c in p.credentials.items()}
        self.assertEqual('NO_RENEWAL_NEEDED_PAUSED',maintain(p).status)
        p=core_fixture.FakePorts();p.credentials={k:replace(c,expires_at=p.time+timedelta(seconds=180)) for k,c in p.credentials.items()}
        result=maintain(p,early_refresh=approval(p.time))
        self.assertEqual('RENEWED_CREATE_RESTORED_PAUSED',result.status)
        self.assertEqual(['pause','disable','renew_read','renew_write','enable'],p.log)
    def test_approval_flags_binding_deadline_and_bool_margin_fail(self):
        for changes in ({'read_authorized':False},{'write_authorized':False},{'early_seconds':True},
                        {'early_seconds':181},{'policy_binding_hash':b'x'*32}):
            p=core_fixture.FakePorts()
            result=maintain(p,early_refresh=approval(p.time,**changes))
            self.assertEqual('RECONCILIATION_REQUIRED_NO_RETRY',result.status);self.assertEqual(0,p.cas_count)
        p=core_fixture.FakePorts()
        for changes in ({'until':p.time},{'until':p.time+timedelta(hours=3)}):
            with self.assertRaises(PermissionError):approval(p.time,**changes).check(p.time)
    def write_call(self,f,a,provider):
        with patch.object(write,'custody',return_value=('exact',)),patch.object(common,'principal'),patch.object(common,'policy',return_value=f.policy):
            return write.run(f,'owner',f.deps,f.fields,f.vault,None,provider,'fixture',early_refresh=a)
    def test_actual_write_transaction_early180_once_and_no_scope_change(self):
        f=write_fixture.Fake();f.old['expires_at']=(f.now+timedelta(seconds=180)).isoformat()
        f.original=(*f.original[:2],*f.deps.cipher.seal(common._PURPOSE,f.locator+f.original[0],json.dumps(f.old).encode()));f.row=f.original
        a=approval(f.now,write_binding_hash=f.locator,policy_binding_hash=common._digest(f.deps.index_key,"google-write-policy-binding-v1",[f.fields[k] for k in common.POLICY_KEYS]))
        provider=Mock(side_effect=lambda old:dict(old,access_token='z'*40,expires_at=(f.now+timedelta(hours=1)).isoformat()))
        self.assertEqual('COMMITTED_EXACT_WRITE_RENEWAL',self.write_call(f,a,provider));self.assertEqual(1,provider.call_count)
        self.assertEqual(2,f.commits);self.assertIsNone(f.marker)
    def test_actual_write_unknown_retains_marker_and_never_retries(self):
        f=write_fixture.Fake();a=approval(f.now,write_binding_hash=f.locator,policy_binding_hash=common._digest(f.deps.index_key,"google-write-policy-binding-v1",[f.fields[k] for k in common.POLICY_KEYS]))
        provider=Mock(side_effect=TimeoutError())
        self.assertEqual('PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY',self.write_call(f,a,provider))
        self.assertIsNotNone(f.marker);self.assertEqual(1,provider.call_count)
    def test_actual_read_transaction_early180_and_wrongbinding_denied(self):
        class ReadFake(read_fixture.Fake):
            def fetchone(self):
                if self.sql=='SELECT clock_timestamp()':return (self.now,)
                return super().fetchone()
        for correct in (True,False):
            f=ReadFake(180);a=approval(f.now,group_id=f.loc,read_binding_hash=f.loc if correct else b'X'*32)
            provider=Mock(side_effect=lambda old:dict(old,access_token='z'*40,expires_at=(f.now+timedelta(hours=1)).isoformat()))
            with patch.object(read,'custody',return_value=('exact',)),patch.object(read,'authorize',side_effect=lambda *args,**kwargs:f.now):
                result=read.run(f,'owner',f.deps,f.payload,None,provider,early_refresh=a)
            self.assertEqual('COMMITTED_EXACT_READ_RENEWAL' if correct else 'PRECHECK_FAILED_NO_EXCHANGE_NO_COMMIT_ATTEMPTED',result)
            self.assertEqual(int(correct),provider.call_count)
    def test_actual_write_refresh_authorization_not_relaxed(self):
        f=write_fixture.Fake();f.policy.refresh_authorized=False;p=Mock()
        result=self.write_call(f,approval(f.now,write_binding_hash=f.locator),p)
        self.assertEqual('PRECHECK_FAILED_NO_EXCHANGE_NO_COMMIT_ATTEMPTED',result);p.assert_not_called()


class Gate:
    """API double only; durable CAS acceptance belongs to gate tests."""
    def __init__(self,now):
        self.row=dict(group_id=b'r'*32,run_id='run-fixture',generation=7,owner_nonce=None,state='RUNNING',inflight=0,
            until=None,database_now=now,opens_at=now,authority_until=now+timedelta(hours=2),closes_at=now+timedelta(hours=2))
        self.calls=[];self.unknown=False
    def snapshot(self):return dict(self.row)
    def pause(self,owner):
        self.calls.append('pause');self.row.update(owner_nonce=owner,state='DRAINING',until=self.row['database_now']+timedelta(seconds=60));return self.snapshot()
    def acknowledge_drained(self,owner):
        self.calls.append('drain');assert self.row['inflight']==0;self.row['state']='DRAINED';return self.snapshot()
    def claim_refresh(self,owner,generation):
        self.calls.append('claim');assert generation==self.row['generation'];self.row['state']='REFRESHING';return self.snapshot()
    def resume(self,owner,generation,verify):
        self.calls.append('resume');assert verify('read-only-locked-cursor') is True
        self.row['state']='RUNNING';self.row['generation']+=1;return self.row['generation']
    def attest_ready(self,owner,verify):
        self.calls.append('heartbeat');assert owner=='c'*64 and verify('read-only-locked-cursor') is True
        return self.row['database_now']+timedelta(seconds=30)
    def mark_unknown(self,owner):self.calls.append('unknown');self.row['state']='UNKNOWN'


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.snapshot=adapter_fixture.fixture();self.conn=adapter_fixture.Connection(self.snapshot);self.gate=Gate(self.conn.now)
    def factory(self,guard,fence,a):
        adapter=PolicyAdapter.__new__(PolicyAdapter);adapter.guard=guard;adapter.client_id='fixture'
        adapter.capture=lambda conn,fence:self.snapshot
        return PrivateMaintenancePorts(adapter=adapter,connection=self.conn,fence=fence,env={'NEXUS_GOOGLE_CLIENT_ID':'fixture'},early_refresh=a)
    def args(self):
        return dict(gate=self.gate,custodian_nonce='c'*64,approval_factory=lambda owner:approval(self.conn.now,owner_nonce=owner),ports_factory=self.factory,
            live_check=lambda a:None,verify_current=lambda cur,a:cur=='read-only-locked-cursor')
    def test_default_off_and_non_mainthread_do_not_pause(self):
        with self.assertRaises(PermissionError):run_once(**self.args())
        errors=[]
        def run():
            try:run_once(**self.args(),enabled=True)
            except PermissionError:errors.append(True)
        t=threading.Thread(target=run);t.start();t.join()
        self.assertEqual([True],errors);self.assertEqual([],self.gate.calls)
    def test_actual_private_ports_core_and_fence_order_no_renewal(self):
        result=run_once(**self.args(),enabled=True)
        self.assertEqual({'status':'RESUMED_VERIFIED','generation':8,'ready_until':self.conn.now+timedelta(seconds=30)},result)
        self.assertEqual(['pause','drain','claim','resume','heartbeat'],self.gate.calls)
        self.assertEqual(0,self.conn.commits)
    def test_unknown_after_claim_retains_fence_no_resume_or_retry(self):
        args=self.args();args['ports_factory']=Mock(side_effect=RuntimeError('private details'))
        result=run_once(**args,enabled=True)
        self.assertEqual('RECONCILIATION_REQUIRED_NO_RETRY',result['status'])
        self.assertEqual(['pause','drain','claim','unknown'],self.gate.calls)
    def test_wrong_group_approval_rejected_before_pause(self):
        args=self.args();args['approval_factory']=lambda owner:approval(self.conn.now,owner_nonce=owner,group_id=b'x'*32)
        result=run_once(**args,enabled=True)
        self.assertEqual('RECONCILIATION_REQUIRED_NO_RETRY',result['status']);self.assertEqual([],self.gate.calls)
    def test_guard_rejects_owner_generation_inflight_and_expiry(self):
        a=approval(self.conn.now);self.gate.pause(a.owner_nonce);self.gate.acknowledge_drained(a.owner_nonce);self.gate.claim_refresh(a.owner_nonce,7)
        g=FencedMaintenanceGuard(gate=self.gate,approval=a,generation=7,live_check=lambda a:None)
        g.assert_current(g.capability)
        for changes in ({'owner_nonce':'foreign'},{'generation':8},{'inflight':1},{'state':'DRAINED'},{'until':self.conn.now}):
            before=self.gate.row.copy();self.gate.row.update(changes)
            with self.assertRaises(PermissionError):g.assert_current(g.capability)
            self.gate.row=before

class JournalAndProcessTests(unittest.TestCase):
    def test_terminal_history_allowed_unknown_rejected_without_mutation(self):
        from fenced_maintenance import FencedLiveChecks
        class Connection:
            def __init__(self,states,now):
                self.autocommit=False;self.closed=False
                self.info=SimpleNamespace(transaction_status=adapter_fixture.TransactionStatus.IDLE)
                self.states=states;self.now=now;self.calls=[]
            def cursor(self):return self
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def execute(self,sql,args=()):self.sql=sql;self.calls.append(sql)
            def fetchone(self):
                if self.sql=='SELECT clock_timestamp()':return (self.now,)
                if self.sql.startswith('SELECT current_user'):return (True,True)
                if 'relowner' in self.sql:return (True,)
                return (all(s in ('applied','conflict','rejected') for s in self.states),)
            def rollback(self):pass
            def close(self):self.closed=True
        now=core_fixture.FakePorts().time
        for states,allowed in ((['applied']*4,True),(['applied','unknown'],False),(['staged'],False),([None],False)):
            conn=Connection(states,now)
            checks=FencedLiveChecks(connect=lambda:conn,clinic_id='clinic',private_user='owner',binding_check=lambda cur,a:None)
            if allowed:self.assertIsNone(checks(approval(now)))
            else:
                with self.assertRaises(PermissionError):checks(approval(now))
            self.assertTrue(conn.closed)
            self.assertTrue(all(sql.startswith('SELECT ') for sql in conn.calls))
            self.assertEqual(states,conn.states)
    def test_child_mainthread_actual_sdk_one_shot_transport_both_profiles(self):
        import os,subprocess,sys
        from pathlib import Path
        root=Path(__file__).resolve().parents[1]
        script=r'''
import json,signal,threading
from types import SimpleNamespace
from unittest.mock import patch
import renew_write_once as write
import read_adapter as read
from read_decoder import READ
from test_fenced_refresh import IntegrationTests
assert threading.current_thread() is threading.main_thread()
# Actual fenced orchestrator + actual private ports/core, dependency doubles.
t=IntegrationTests('test_actual_private_ports_core_and_fence_order_no_renewal')
r=t.run();assert r.wasSuccessful()
calls=[]
def opener(*handlers):
    class Response:
        code=200
        def __init__(self,data):self.data=data
        def read(self,n):return json.dumps(self.data).encode()
        def close(self):pass
    class Opener:
        def open(self,request,timeout):
            calls.append(request.full_url)
            scopes=[READ,'openid'] if len(calls)==1 else write.SCOPES
            return Response(dict(access_token='a'*40,refresh_token='z'*40,expires_in=3600,token_type='Bearer',scope=' '.join(scopes)))
    return Opener()
env={'NEXUS_GOOGLE_CLIENT_ID':'fixture','NEXUS_GOOGLE_CLIENT_SECRET':'fixture-not-secret'}
with patch('socket.socket',side_effect=AssertionError('network forbidden')),patch.object(write,'build_opener',side_effect=opener):
    for adapter,scopes in ((read,[READ,'openid']),(write,write.SCOPES)):
        transport=write.OnceTransport()
        out=adapter.exchange({'refresh_token':'r'*40,'granted_scopes':scopes},env,transport)
        assert out['refresh_token']=='z'*40 and transport.used
        try:transport(write.ENDPOINT,method='POST',body=b'x')
        except Exception:pass
        else:raise AssertionError('second transport call accepted')
        assert signal.getitimer(signal.ITIMER_REAL)==(0.0,0.0)
assert calls==[write.ENDPOINT,write.ENDPOINT]
print('CHILD_MAINTHREAD_SDK_BOTH_EXACTLY_ONCE_OK')
'''
        # Do NOT inherit parent's environment or any credentials.
        env={'PYTHONPATH':os.pathsep.join(str(root/p) for p in ('.test-deps','nexus_integrado','nexus_integrado/tests','private_maintenance','private_maintenance/supplied'))}
        result=subprocess.run([sys.executable,'-c',script],cwd=root,env=env,text=True,capture_output=True,timeout=15)
        self.assertEqual(0,result.returncode,result.stderr)
        self.assertEqual('CHILD_MAINTHREAD_SDK_BOTH_EXACTLY_ONCE_OK',result.stdout.strip())

class ConcreteGateIntegrationTests(unittest.TestCase):
    def setUp(self):
        import test_pilot_refresh_fence as concrete
        from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
        self.db=concrete.Database();self.start=self.db.now;self.deadline=self.start+timedelta(hours=2)
        self.db.db.execute('UPDATE nexus_family_pilot_window SET opens_at=?,closes_at=?',(self.start,self.deadline))
        self.db.db.execute('UPDATE nexus_pilot_refresh_v1.fences SET group_id=?,authority_until=?',(b'r'*32,self.deadline));self.db.db.commit()
        args=dict(group_id=b'r'*32,clinic_id='clinic',run_id='run',enabled=True)
        self.gate=PostgresPilotRefreshFence(connect=lambda:self.db.connect('private'),principal='private',mode='maintenance',**args)
        self.runtime=PostgresPilotRefreshFence(connect=lambda:self.db.connect('runtime'),principal='runtime',**args)
        s=adapter_fixture.fixture();self.s=replace(s,policy=replace(s.policy,valid_until=self.deadline),
            read=replace(s.read,expires_at=self.start+timedelta(hours=1)),write=replace(s.write,expires_at=self.start+timedelta(hours=1)))
        self.conn=adapter_fixture.Connection(self.s);self.conn.now=self.start;self.renewals=[]
    def make_approval(self,owner):
        return approval(self.start,owner_nonce=owner,run_id='run',valid_from=self.start,until=self.deadline,run_closes_at=self.deadline,run_opens_at=self.deadline-timedelta(hours=2))
    def verify(self,cur,a):
        # Genuine gate cursor; no provider I/O and no DML in verifier.
        cur.execute('SELECT clock_timestamp()');a.check(cur.fetchone()[0]);return True
    def factory(self,guard,fence,a):
        adapter=PolicyAdapter.__new__(PolicyAdapter);adapter.guard=guard;adapter.client_id='fixture'
        adapter.user='private';adapter.fields={};adapter.payload={};adapter.deps=None;adapter.store=None;adapter.vault=None
        adapter.capture=lambda conn,fence:self.s
        def cas(conn,fence,expected,enable):
            guard.assert_current(fence)
            assert expected.policy==self.s.policy
            self.s=replace(self.s,policy=replace(self.s.policy,revision=self.s.policy.revision+1,create_authorized=enable))
            return self.s
        adapter.cas=cas
        return PrivateMaintenancePorts(adapter=adapter,connection=self.conn,fence=fence,env={'NEXUS_GOOGLE_CLIENT_ID':'fixture'},early_refresh=a)
    def args(self):
        return dict(gate=self.gate,approval_factory=self.make_approval,ports_factory=self.factory,live_check=lambda a:None,
                    verify_current=self.verify,custodian_nonce='c'*64,enabled=True)
    def test_actual_gate_owner_valid_and_heartbeat_after_known_ack(self):
        result=run_once(**self.args())
        self.assertEqual('RESUMED_VERIFIED',result['status']);self.assertEqual(2,result['generation'])
        row=self.gate.snapshot();self.assertEqual('c'*64,row['custodian_nonce']);self.assertGreater(row['refresh_ready_until'],self.db.now)
        with self.runtime.operation(kind='worker',expected_generation=2):pass
    def test_resume_commit_unknown_never_attests_ready(self):
        from nexus_adaptacao.pilot_refresh_fence_pg import FenceUnavailable
        original=self.gate.resume
        def lost(*args):self.db.fail_commit=True;return original(*args)
        with patch.object(self.gate,'resume',side_effect=lost),patch.object(self.gate,'attest_ready',wraps=self.gate.attest_ready) as attest:
            result=run_once(**self.args());attest.assert_not_called()
        self.assertEqual('RECONCILIATION_REQUIRED_NO_RETRY',result['status'])
        self.assertIsNone(self.gate.snapshot()['refresh_ready_until'])
        with self.assertRaises(FenceUnavailable):
            with self.runtime.operation(kind='request'):pass
    def test_real_admitted_thread_finishes_while_private_waits_drain(self):
        entered=threading.Event();release=threading.Event();errors=[]
        def operation():
            try:
                with self.runtime.operation(kind='worker'):entered.set();release.wait(2)
            except Exception as error:errors.append(type(error))
        worker=threading.Thread(target=operation);worker.start();self.assertTrue(entered.wait(1))
        timer=threading.Timer(.1,release.set);timer.start()
        result=run_once(**self.args());worker.join(2);timer.join()
        self.assertEqual([],errors);self.assertEqual('RESUMED_VERIFIED',result['status'])
    def test_virtual_two_hours_actual_gate_ports_core_finite_loop(self):
        from fenced_maintenance import run_finite
        def sleep(seconds):
            self.db.now+=timedelta(seconds=seconds);self.conn.now=self.db.now
        def renewed(kind):
            def run(*args,**kwargs):
                # Fake storage/provider boundary; actual PrivateMaintenancePorts
                # and core call both supplied renewer entry points. Real renewer
                # SQL/SDK contracts are independently covered above.
                self.renewals.append((kind,self.db.now));self.s=replace(self.s,**{kind:replace(getattr(self.s,kind),expires_at=self.db.now+timedelta(hours=1))})
                return 'COMMITTED_EXACT_'+kind.upper()+'_RENEWAL'
            return run
        with patch.object(read,'run',side_effect=renewed('read')),patch.object(write,'run',side_effect=renewed('write')):
            result=run_finite(**self.args(),inspect_credentials=lambda a:{'read':self.s.read,'write':self.s.write},
                deadline=self.deadline,clock=lambda:self.db.now,sleep=sleep)
        self.assertEqual('FINITE_RUN_ENDED',result['status']);self.assertEqual(2,result['cycles'])
        self.assertGreater(result['heartbeats'],600);self.assertEqual(self.deadline,self.db.now)
        self.assertEqual(['read','write','read','write'],[kind for kind,now in self.renewals])
        self.assertEqual([3420,3420,6840,6840],[int((now-self.start).total_seconds()) for kind,now in self.renewals])
        self.assertEqual((3,'RUNNING'),self.db.db.execute('SELECT generation,state FROM nexus_pilot_refresh_v1.fences').fetchone())
        self.assertEqual('c'*64,self.db.db.execute('SELECT custodian_nonce FROM nexus_pilot_refresh_v1.fences').fetchone()[0])
    def test_loop_unknown_stops_no_second_renewal_no_heartbeat_release(self):
        from fenced_maintenance import run_finite
        self.s=replace(self.s,read=replace(self.s.read,expires_at=self.start+timedelta(seconds=100)))
        with patch.object(read,'run',return_value='PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY') as renew,patch.object(write,'run') as write_renew:
            result=run_finite(**self.args(),inspect_credentials=lambda a:{'read':self.s.read,'write':self.s.write},
                deadline=self.deadline,clock=lambda:self.db.now,sleep=lambda seconds:None)
        self.assertEqual('RECONCILIATION_REQUIRED_NO_RETRY',result['status']);self.assertEqual(1,renew.call_count);write_renew.assert_not_called()
        self.assertEqual('UNKNOWN',self.gate.snapshot()['state'])
    def test_prepare_sixty_seconds_before_open_keeps_full_two_hour_window(self):
        from fenced_maintenance import run_finite
        self.deadline=self.start+timedelta(seconds=7260)
        self.db.db.execute('UPDATE nexus_family_pilot_window SET opens_at=?,closes_at=?',(self.start+timedelta(seconds=60),self.deadline))
        self.db.db.execute('UPDATE nexus_pilot_refresh_v1.fences SET authority_until=?',(self.deadline,));self.db.db.commit()
        self.s=replace(self.s,policy=replace(self.s.policy,valid_until=self.deadline),
            read=replace(self.s.read,expires_at=self.deadline+timedelta(seconds=121)),
            write=replace(self.s.write,expires_at=self.deadline+timedelta(seconds=121)))
        observed=[]
        def sleep(seconds):
            if not observed:
                row=self.gate.snapshot();self.assertLess(self.db.now,row['opens_at'])
                self.assertGreater(row['refresh_ready_until'],self.db.now);observed.append(True)
            self.db.now+=timedelta(seconds=seconds);self.conn.now=self.db.now
        result=run_finite(**self.args(),inspect_credentials=lambda a:{'read':self.s.read,'write':self.s.write},
            deadline=self.deadline,clock=lambda:self.db.now,sleep=sleep)
        self.assertEqual('FINITE_RUN_ENDED',result['status']);self.assertEqual(0,result['cycles'])
        self.assertEqual([True],observed);self.assertEqual(self.deadline,self.db.now)
        opens,closes=self.db.db.execute('SELECT opens_at,closes_at FROM nexus_family_pilot_window').fetchone()
        self.assertEqual(timedelta(hours=2),closes-opens)
    def test_final_vault_margin_refreshes_deadline_plus_thirty_not_plus121(self):
        from fenced_maintenance import run_finite
        self.s=replace(self.s,read=replace(self.s.read,expires_at=self.deadline+timedelta(seconds=30)),
            write=replace(self.s.write,expires_at=self.deadline+timedelta(seconds=121)))
        def sleep(seconds):self.db.now+=timedelta(seconds=seconds);self.conn.now=self.db.now
        calls=[]
        def renewed(*args,**kwargs):
            calls.append(self.db.now);self.s=replace(self.s,read=replace(self.s.read,expires_at=self.db.now+timedelta(hours=1)))
            return 'COMMITTED_EXACT_READ_RENEWAL'
        with patch.object(read,'run',side_effect=renewed),patch.object(write,'run') as w:
            result=run_finite(**self.args(),inspect_credentials=lambda a:{'read':self.s.read,'write':self.s.write},
                deadline=self.deadline,clock=lambda:self.db.now,sleep=sleep)
        self.assertEqual('FINITE_RUN_ENDED',result['status']);self.assertEqual(1,result['cycles'])
        self.assertEqual([self.start+timedelta(seconds=7050)],calls);w.assert_not_called()
