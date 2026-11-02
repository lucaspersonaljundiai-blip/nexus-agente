"""Serialized DBAPI doubles only: not a PostgreSQL/ACL/control-plane proof."""
import copy,threading,unittest
from enum import IntEnum
from types import SimpleNamespace
from dataclasses import replace
from unittest.mock import patch
import test_quarantine_plan as fixtures
from quarantine_plan import HISTORICAL,BLOCKED
from transactional_adapter import AdministrativeCustody,QuarantineAdapter,LOCK_SQL

class DB:
 def __init__(self):
  f=fixtures.Test();f.setUp();self.o=f.o;self.now=f.now
  self.fence=self.o.fence;self.audit=[];self.claim=self.o.execution_claim
  self.mutex=threading.Lock();self.claim_mutex=threading.Lock();self.attempts=set()
  self.fail=None;self.commits=0;self.rollbacks=0;self.events=[]
class Status(IntEnum):
 IDLE=0
 INTRANS=2
class Conn:
 autocommit=False
 closed=False
 def __init__(self,db):self.db=db;self.held=False;self.pending=None;self.rows=[];self.info=SimpleNamespace(transaction_status=Status.IDLE)
 def cursor(self):return self
 def execute(self,sql,params=None):
  self.db.events.append('lock' if sql==LOCK_SQL else 'cas_audit')
  if sql==LOCK_SQL:
   if not self.db.mutex.acquire(blocking=False):raise RuntimeError('lock unavailable')
   self.held=True;return
  if not self.held:raise AssertionError('No transaction lock')
  p=params;f=self.db.fence
  if self.db.fail=='cas' or f.state!='UNKNOWN' or f.generation!=p['generation']:
   self.rows=[];return
  self.pending=(replace(f,state='CLOSED'),(p['reconciliation_id'],HISTORICAL,False))
  if self.db.fail=='audit':raise RuntimeError('audit failed')
  self.rows=[self.pending[1]]
 def fetchone(self):return self.rows.pop(0) if self.rows else None
 def commit(self):
  self.db.commits+=1
  if self.pending:
   self.db.fence=self.pending[0];self.db.audit.append(self.pending[1])
  if self.db.fail=='commit':raise RuntimeError('ACK lost')
  if self.db.fail=='interrupt':raise KeyboardInterrupt()
 def rollback(self):self.db.rollbacks+=1;self.pending=None
 def close(self):
  self.closed=True
  if self.held:self.db.mutex.release();self.held=False
class Custody(AdministrativeCustody):
 def __init__(self,db):self.db=db
 def authenticate_consume_and_exclude(self,rid):
  self.db.events.append('authenticate_consume')
  if self.db.fail=='auth':raise PermissionError()
  # Fake durable store persists across adapter instances; original claim untouched.
  key=(self.db.o.fence.run,self.db.o.fence.generation)
  with self.db.claim_mutex:
   if key in self.db.attempts:raise PermissionError('Consumed or uncertain')
   self.db.attempts.add(key)
 def connect_private(self):
  c=Conn(self.db)
  if self.db.fail=='busy':c.info.transaction_status=Status.INTRANS
  if self.db.fail=='autocommit':c.autocommit=True
  self.db.connection=c
  return c
 def lock_scope(self,cur):self.db.events.append('canonical_lock')
 def observe_locked(self,cur):return replace(self.db.o,fence=self.db.fence),self.db.now
 def verify_authorized_preimage(self,cur,o,rid):
  if self.db.fail=='approval_mismatch':raise PermissionError()
 def verify_precommit(self,cur,o,rid):
  if self.db.fail=='revalidate':raise PermissionError()
  assert self.db.claim==o.execution_claim
 def verify_independent_readback(self,rid,o,expected):
  self.db.events.append('readback')
  if self.db.fail=='readback':raise PermissionError()
  assert self.db.fence==expected and self.db.claim==o.execution_claim
  assert self.db.audit==[(rid,HISTORICAL,False)]

class Tests(unittest.TestCase):
 def setUp(self):
  self.net=patch('socket.socket',side_effect=AssertionError('network forbidden'));self.net.start();self.addCleanup(self.net.stop)
 def test_exact_close_audit_and_original_claim_preserved(self):
  d=DB();r=QuarantineAdapter(Custody(d)).close_once('e'*64)
  self.assertEqual(r.status,BLOCKED);self.assertFalse(r.operational);self.assertFalse(r.retry_allowed)
  self.assertEqual(d.claim,d.o.execution_claim);self.assertEqual(d.fence,replace(d.o.fence,state='CLOSED'))
  self.assertEqual(d.events,['authenticate_consume','canonical_lock','lock','cas_audit','readback'])
 def test_cas_miss_audit_failure_and_revalidation_rollback(self):
  for failure in ('approval_mismatch','cas','audit','revalidate'):
   d=DB();d.fail=failure;r=QuarantineAdapter(Custody(d)).close_once('e'*64)
   self.assertEqual(r.status,'HELD_REJECTED_NO_RETRY');self.assertEqual(d.commits,0)
   self.assertEqual(d.rollbacks,1);self.assertEqual(d.audit,[]);self.assertEqual(d.fence,d.o.fence)
 def test_uncertain_commit_or_cancel_no_readback_no_retry_new_instance(self):
  for failure in ('commit','interrupt'):
   d=DB();d.fail=failure;r=QuarantineAdapter(Custody(d)).close_once('e'*64)
   self.assertEqual(r.status,'HELD_UNCERTAIN_NO_RETRY');self.assertNotIn('readback',d.events)
   self.assertEqual(d.rollbacks,0);self.assertEqual(d.commits,1)
   d.fail=None;r2=QuarantineAdapter(Custody(d)).close_once('f'*64)
   self.assertEqual(r2.status,'HELD_REJECTED_NO_RETRY');self.assertEqual(d.commits,1)
 def test_readback_failure_never_operational(self):
  d=DB();d.fail='readback';r=QuarantineAdapter(Custody(d)).close_once('e'*64)
  self.assertEqual(r.status,'HELD_UNCERTAIN_NO_RETRY');self.assertEqual(d.commits,1);self.assertEqual(d.rollbacks,0)
 def test_concurrent_distinct_reconciliation_ids_one_durable_attempt(self):
  d=DB();results=[];start=threading.Barrier(2)
  def run(letter):start.wait();results.append(QuarantineAdapter(Custody(d)).close_once(letter*64).status)
  threads=[threading.Thread(target=run,args=(x,)) for x in 'ef']
  for t in threads:t.start()
  for t in threads:t.join(2);self.assertFalse(t.is_alive())
  self.assertCountEqual(results,[BLOCKED,'HELD_REJECTED_NO_RETRY']);self.assertEqual(d.commits,1);self.assertEqual(len(d.audit),1)
 def test_no_custody_implementation_or_auth_failure_no_sql(self):
  with self.assertRaises(TypeError):QuarantineAdapter(object())
  d=DB();d.fail='auth';r=QuarantineAdapter(Custody(d)).close_once('e'*64)
  self.assertEqual(d.events,['authenticate_consume']);self.assertEqual(r.status,'HELD_REJECTED_NO_RETRY')
 def test_busy_foreign_connection_and_invalid_id_untouched(self):
  for failure in ('busy','autocommit'):
   d=DB();d.fail=failure;r=QuarantineAdapter(Custody(d)).close_once('e'*64)
   self.assertEqual(r.status,'HELD_REJECTED_NO_RETRY');self.assertEqual(d.events,['authenticate_consume'])
   self.assertEqual(d.rollbacks,0);self.assertEqual(d.commits,0);self.assertFalse(d.connection.closed)
  d=DB();r=QuarantineAdapter(Custody(d)).close_once('invalid')
  self.assertEqual(d.events,[]);self.assertEqual(d.attempts,set());self.assertEqual(r.stage,'invalid_reconciliation_id')
if __name__=='__main__':unittest.main(verbosity=2)
