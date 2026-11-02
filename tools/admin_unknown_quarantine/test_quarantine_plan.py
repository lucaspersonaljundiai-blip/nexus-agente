import unittest
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from quarantine_plan import *

class Test(unittest.TestCase):
 def setUp(self):
  self.now=datetime(2026,11,2,21,30,tzinfo=timezone.utc)
  f=Fence(b'g'*32,'fixture-clinic','fixture-run',2,'a'*64,'b'*64,self.now-timedelta(minutes=3),self.now+timedelta(minutes=40))
  self.o=Observation(f,self.now,'c'*64,b'g'*32,b'w'*32,b'p'*32,4,False,self.now+timedelta(minutes=30),self.now+timedelta(minutes=30),ASSERTIONS,'READ_24H_SUCCESS_NOT_AVAILABILITY_NOT_WRITE',tuple((k,'d'*64) for k in sorted(EVIDENCE)))
 def make(self,o=None,**kw):return plan(o or self.o,reconciliation_id=kw.get('id','e'*64),now=kw.get('now',self.now))
 def test_only_closed_preserves_owner_claim_generation_and_all_blocks(self):
  p=self.make();self.assertEqual(p.fence_after,replace(self.o.fence,state='CLOSED'))
  self.assertFalse(p.operational);self.assertFalse(p.executable_without_verified_adapter)
  self.assertEqual(p.historical_outcome,'INDETERMINATE_NOT_REPLAYED')
  self.assertEqual(p.params['execution_claim'],self.o.execution_claim)
  self.assertEqual(p.sql.count('UPDATE nexus_pilot_refresh_v1.fences'),1)
  self.assertIn("SET state='CLOSED'",p.sql)
  for forbidden in ('DELETE FROM','SET create_authorized','SET owner_nonce','ON CONFLICT','SET run_id',"state='RUNNING'"):
   self.assertNotIn(forbidden,p.sql)
 def test_each_missing_external_or_db_assertion_blocks(self):
  for key in ASSERTIONS:
   with self.subTest(key=key),self.assertRaises(ValueError):self.make(replace(self.o,assertions=ASSERTIONS-{key}))
 def test_stale_or_foreign_or_unsafe_preimages_block(self):
  bad=[replace(self.o,create_enabled=True),replace(self.o,policy_revision=True),replace(self.o,read_binding=b'x'*32),replace(self.o,read_result='WRITE_SUCCESS'),replace(self.o,read_expires=self.now),replace(self.o,write_expires=self.now),replace(self.o,observed_at=self.now-timedelta(seconds=31)),replace(self.o,fence=replace(self.o.fence,state='RUNNING')),replace(self.o,fence=replace(self.o.fence,readiness=self.now)),replace(self.o,fence=replace(self.o.fence,maintenance_until=self.now+timedelta(seconds=1)))]
  for o in bad:
   with self.assertRaises(ValueError):self.make(o)
 def test_identity_reuse_and_unqualified_evidence_block(self):
  for old in (self.o.execution_claim,self.o.fence.owner,self.o.fence.custodian):
   with self.assertRaises(ValueError):self.make(id=old)
  for evidence in ((),self.o.evidence[:-1]+(self.o.evidence[0],),self.o.evidence[:-1]+(('approval','raw private payload'),)):
   with self.assertRaises(ValueError):self.make(replace(self.o,evidence=evidence))
 def test_commit_uncertainty_never_releases_or_retries(self):
  for ack in (False,True):
   for matched in (False,True):
    self.assertEqual(classify_completion(commit_acknowledged=ack,readback_matches=matched),BLOCKED if ack and matched else 'HELD_UNCERTAIN_NO_RETRY')
if __name__=='__main__':unittest.main(verbosity=2)
