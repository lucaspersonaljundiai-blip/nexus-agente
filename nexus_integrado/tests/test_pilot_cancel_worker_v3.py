"""Focused ordering checks. SQL stages are doubled; transport is synthetic."""
import unittest
from types import SimpleNamespace
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from nexus_adaptacao import pilot_cancel_worker_v3 as m
from nexus_adaptacao.calendar_write_candidate import (WriteIntent,TestCalendarGrant,CalendarWriteCandidate,HttpResponse,WRITE_SCOPE)

class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,10,30,12,tzinfo=timezone.utc)
        self.i=WriteIntent('clinic','calendar','professional','unit','booking','cancel-op','cancel',self.now,self.now+timedelta(minutes=30),'"v1"')
        self.cmd=m.CancelCommand(SimpleNamespace(),self.i,'confirm','a'*64)
        self.exists=False;self.claim_committed=False;self.finalized=False;self.queued=False
        self.tx=0;self.fail_commit=None;self.http=[];self.unknown=False
        self.addCleanup(patch.stopall)
        patch.object(m,'stage_first_cancel_claim_v3_in_transaction',side_effect=self.stage_claim).start()
        patch.object(m,'stage_first_cancel_v3_in_transaction',side_effect=self.stage_final).start()
    def stage_claim(self,*args,**kw):self.exists=True
    def stage_final(self,*args,**kw):self.finalized=True
    @contextmanager
    def connect(self):
        self.tx+=1;n=self.tx
        owner=self
        class Cursor:
            connection=SimpleNamespace(autocommit=False)
            result=None
            def execute(self,sql,args=()):
                if sql=='SHOW transaction_isolation':self.result=('read committed',)
                elif sql.startswith('SELECT operation_id'):self.result=('cancel-op',) if owner.exists else None
                elif sql.startswith('SELECT state,fingerprint'):self.result=('claimed',owner.i.fingerprint,'confirm','a'*64)
                else:self.result=None
            def fetchone(self):return self.result
            def close(self):pass
        yield SimpleNamespace(cursor=Cursor)
        if n==self.fail_commit:raise OSError('synthetic commit ACK failure')
        if n==1:self.claim_committed=True
    @contextmanager
    def authority(self,command):yield lambda cur,cmd,phase:cmd==self.cmd
    def notice(self,cur,cmd):
        self.assertTrue(self.finalized);self.queued=True;return True
    def factory(self,command,guard):
        self.assertTrue(self.claim_committed)
        grant=TestCalendarGrant('clinic','calendar','professional','unit',self.now+timedelta(hours=1),'x'*25,(WRITE_SCOPE,),True)
        def transport(req):
            self.assertTrue(self.claim_committed)
            self.http.append(req.method)
            if req.method=='DELETE':
                self.assertEqual(req.headers['If-Match'],'"v1"')
                if self.unknown:raise TimeoutError()
                return HttpResponse(204)
            return HttpResponse(200,dict(id=self.i.event_id,etag='"v1"',status='confirmed',
                summary='NEXUS - TESTE FICTICIO',start={'dateTime':self.i.start.isoformat()},
                end={'dateTime':self.i.end.isoformat()},extendedProperties={'private':{'nexusOwner':self.i.owner}}))
        return CalendarWriteCandidate(grant,transport=transport,clock=lambda:self.now,prewrite_check=guard)
    def worker(self):return m.PilotCancelWorkerV3(connect=self.connect,authority=self.authority,candidate_factory=self.factory,stage_notice=self.notice,enabled=True)
    def test_claim_commit_precedes_provider_and_outbox_follows_finalization(self):
        result=self.worker().run_once(self.cmd)
        self.assertEqual(result,m.CancelProgress('applied',True,True))
        self.assertEqual(self.http,['GET','DELETE']);self.assertTrue(self.queued)
    def test_claim_commit_failure_never_calls_provider(self):
        self.fail_commit=1
        self.assertEqual(self.worker().run_once(self.cmd).state,'reconciliation_required')
        self.assertEqual(self.http,[]);self.assertFalse(self.queued)
    def test_unknown_delete_never_finalizes_or_queues(self):
        self.unknown=True
        self.assertEqual(self.worker().run_once(self.cmd).state,'reconciliation_required')
        self.assertEqual(self.http.count('DELETE'),1)
        self.assertFalse(self.finalized);self.assertFalse(self.queued)
    def test_existing_operation_never_retries_delete(self):
        self.exists=True
        self.assertEqual(self.worker().run_once(self.cmd).state,'reconciliation_required')
        self.assertEqual(self.http,[])
    def test_final_commit_failure_does_not_claim_durable_confirmation(self):
        self.fail_commit=3
        result=self.worker().run_once(self.cmd)
        self.assertEqual(result,m.CancelProgress('reconciliation_required',False,False))
        self.assertEqual(self.http.count('DELETE'),1)
