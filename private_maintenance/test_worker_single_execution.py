"""Offline actual wiring/worker tests with serialized fake DBAPI, no PostgreSQL."""
import contextlib
import io
import os
import signal
import threading
import unittest
from unittest.mock import Mock,patch
import test_concrete_wiring as fixture
import custodian_worker as worker

class Database:
    def __init__(self):
        self.lock=threading.Lock();self.claim=None;self.commits=0;self.lost_ack=False;self.events=[]
    def connection(self,source):
        db=self
        class Cursor(fixture.Cursor):
            claim_result=False
            def execute(self,sql,args=()):
                self.claim_result=False
                if sql.startswith('SELECT execution_claim_nonce,execution_claimed_at'):
                    assert sql.endswith('FOR UPDATE')
                    self.conn.locked=True;db.lock.acquire();self.claim_result=True
                    self.result=(None,None) if db.claim is None else (db.claim,self.conn.now)
                elif sql.startswith('UPDATE nexus_pilot_refresh_v1.private_approvals'):
                    assert 'execution_claim_nonce IS NULL AND execution_claimed_at IS NULL' in sql
                    assert 'revoked=FALSE' in sql and 'clock_timestamp()<approved_until' in sql
                    assert self.conn.locked;self.claim_result=True
                    owner,group,run,custodian,ref,code,deploy=args
                    w=source.w
                    assert (group,run,custodian,ref,code,deploy)==(w.read_hash,w.run_id,w.custodian_nonce,'approval',w.code_hash,w.deployment_ref)
                    self.conn.pending=owner if db.claim is None else None
                    self.result=(owner,self.conn.now) if db.claim is None else None
                    db.events.append('cas')
                else:super().execute(sql,args)
            def fetchone(self):
                value=self.result
                if self.claim_result:self.result=None
                return value
        class Conn(fixture.Connection):
            def __init__(self):
                super().__init__(source.conn.now);self.row=source.conn.row;self.pending=None;self.locked=False
            def cursor(self):return Cursor(self)
            def commit(self):
                if self.pending is not None:db.claim=self.pending
                db.commits+=1;db.events.append('commit')
                if db.lost_ack:raise OSError('lost commit ACK')
            def rollback(self):
                super().rollback()
                if self.locked:self.locked=False;db.lock.release()
        return Conn()

class ClaimTests(unittest.TestCase):
    def source(self,db):
        f=fixture.WiringTests();f.setUp();self.addCleanup(f.doCleanups)
        f.w.connect=lambda:db.connection(f)
        return f
    def test_commit_precedes_effects_and_second_same_object_denied(self):
        db=Database();f=self.source(db)
        def execute(**kw):
            self.assertIsNotNone(db.claim);self.assertEqual(db.events[-1],'commit')
            return {'status':'FINITE_RUN_ENDED'}
        with patch('fenced_maintenance.run_finite',side_effect=execute) as run:
            self.assertEqual(f.w.run(enabled=True)['status'],'FINITE_RUN_ENDED')
            self.assertEqual(f.w.run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY')
            self.assertEqual(run.call_count,1)
        self.assertEqual(db.commits,1)
    def test_lost_commit_ack_never_provider_and_restart_cannot_resume(self):
        db=Database();db.lost_ack=True;f=self.source(db)
        with patch('fenced_maintenance.run_finite') as run:
            self.assertEqual(f.w.run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY')
            db.lost_ack=False;again=self.source(db)
            self.assertEqual(again.w.run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY')
            run.assert_not_called()
        self.assertIsNotNone(db.claim);self.assertEqual(db.commits,1)
    def test_lost_resume_ack_then_restart_cannot_reenter_even_gate_running(self):
        db=Database();f=self.source(db)
        with patch('fenced_maintenance.run_finite',return_value={'status':'RECONCILIATION_REQUIRED_NO_RETRY','gate_state':'RUNNING'}) as run:
            f.w.run(enabled=True);self.source(db).w.run(enabled=True)
            self.assertEqual(run.call_count,1)
        self.assertIsNotNone(db.claim)
    def test_two_concurrent_cas_only_one_committed_owner(self):
        db=Database();sources=[self.source(db),self.source(db)];start=threading.Barrier(2);out=[]
        def claim(f):
            start.wait()
            try:out.append(('ok',f.w._claim_execution()))
            except PermissionError:out.append(('denied',None))
        threads=[threading.Thread(target=claim,args=(f,)) for f in sources]
        for t in threads:t.start()
        for t in threads:t.join(5);self.assertFalse(t.is_alive())
        self.assertEqual(sorted(k for k,v in out),['denied','ok']);self.assertEqual(db.commits,1)
    def test_custody_screens_column_select_not_only_table_privileges(self):
        db=Database();f=self.source(db)
        f.w._custody(f.conn.cursor())
        self.assertTrue(any("has_any_column_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')" in sql for sql in f.conn.calls))
        f.conn.custody=(True,False,True)
        with self.assertRaises(PermissionError):f.w._custody(f.conn.cursor())
    def test_revoked_or_hash_mismatch_never_claims(self):
        for index,value in ((10,True),(15,'0'*64),(16,'other-deploy')):
            db=Database();f=self.source(db);row=list(f.conn.row);row[index]=value;f.conn.row=tuple(row)
            with patch('fenced_maintenance.run_finite') as run:
                self.assertEqual(f.w.run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY');run.assert_not_called()
            self.assertIsNone(db.claim);self.assertEqual(db.commits,0)
    def test_signal_during_effect_preserves_claim_and_no_restart(self):
        db=Database();f=self.source(db)
        def effect(**kwargs):worker.terminate(signal.SIGTERM,None)
        with patch('fenced_maintenance.run_finite',side_effect=effect) as run:
            with self.assertRaises(worker.WorkerTermination):f.w.run(enabled=True)
            self.assertEqual(self.source(db).w.run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY')
            self.assertEqual(run.call_count,1)
        self.assertIsNotNone(db.claim)

    def test_signal_after_claim_commit_ack_never_starts_effects(self):
        db=Database();f=self.source(db);connect=f.w.connect
        def interrupted_connection():
            conn=connect();commit=conn.commit
            def interrupted_commit():
                commit();worker.terminate(signal.SIGTERM,None)
            conn.commit=interrupted_commit;return conn
        f.w.connect=interrupted_connection
        with patch('fenced_maintenance.run_finite') as run:
            with self.assertRaises(worker.WorkerTermination):f.w.run(enabled=True)
            self.assertEqual(self.source(db).w.run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY')
            run.assert_not_called()
        self.assertIsNotNone(db.claim)

class WrapperTests(unittest.TestCase):
    def call(self,execute,*,run=True,load=None):
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(worker.cli,'load_manifest',side_effect=load or (lambda p:{})))
            stack.enter_context(patch.object(worker.cli,'exclusive_process',side_effect=lambda p:contextlib.nullcontext()))
            invoke=stack.enter_context(patch.object(worker.cli,'execute',side_effect=execute))
            parked=stack.enter_context(patch.object(worker,'park',side_effect=worker.WorkerTermination))
            output=stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            result=worker.main(['--manifest','unused']+(['--run'] if run else []))
            return result,invoke.call_count,parked.call_count,output.getvalue()
    def test_default_readonly_and_terminal_parks_once(self):
        def inspect(manifest,**kw):
            self.assertFalse(kw['run']);return {'status':'READ_ONLY_BINDINGS_VALIDATED_NOT_READY'}
        result,calls,parks,out=self.call(inspect,run=False)
        self.assertEqual((result,calls,parks),(0,1,1));self.assertIn('NOT_READY',out)
    def test_completed_or_unknown_never_retries(self):
        for status in ('FINITE_RUN_ENDED','RECONCILIATION_REQUIRED_NO_RETRY'):
            result,calls,parks,out=self.call(lambda *a,**k:{'status':status})
            self.assertEqual((result,calls,parks),(0,1,1))
    def test_signal_before_effect_never_executes_or_parks(self):
        def stop(path):worker.terminate(signal.SIGTERM,None)
        result,calls,parks,out=self.call(lambda *a,**k:None,load=stop)
        self.assertEqual((result,calls,parks),(0,0,0))
    def test_signal_during_effect_does_not_return_to_loop_or_park(self):
        def stop(*a,**k):os.kill(os.getpid(),signal.SIGTERM)
        result,calls,parks,out=self.call(stop)
        self.assertEqual((result,calls,parks),(0,1,0))
    def test_park_has_only_sleep_and_no_retry(self):
        with patch.object(worker.time,'sleep',side_effect=[None,worker.WorkerTermination]) as sleep:
            with self.assertRaises(worker.WorkerTermination):worker.park()
        self.assertEqual(sleep.call_args_list,[unittest.mock.call(3600),unittest.mock.call(3600)])
    def test_raw_exception_redacted_and_terminal(self):
        def fail(*a,**k):raise RuntimeError('SECRET_MARKER')
        result,calls,parks,out=self.call(fail)
        self.assertEqual((result,calls,parks),(0,1,1));self.assertNotIn('SECRET_MARKER',out)

if __name__=='__main__':unittest.main()
