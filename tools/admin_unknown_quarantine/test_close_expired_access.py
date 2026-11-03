import unittest
from dataclasses import replace
from datetime import timedelta
import test_quarantine_plan as existing
import quarantine_plan as q
from concrete_custody import ConcreteCustody
from transactional_adapter import AdministrativeCustody
class CloseExpired(unittest.TestCase):
 def setUp(self):
  f=existing.Test();f.setUp();self.o=f.o;self.now=f.now
 def plan(self,o=None,mode=True):return q.plan(o or self.o,reconciliation_id='e'*64,now=self.now,allow_expired_access=mode)
 def test_expired_both_only_explicit_mode(self):
  o=replace(self.o,read_expires=self.now-timedelta(days=3),write_expires=self.now-timedelta(days=1))
  with self.assertRaises(ValueError):self.plan(o,False)
  p=self.plan(o);self.assertEqual(p.fence_after,replace(o.fence,state='CLOSED'));self.assertFalse(p.operational);self.assertEqual(p.params['execution_claim'],o.execution_claim)
 def test_default_still_strict(self):
  with self.assertRaises(ValueError):q.plan(replace(self.o,read_expires=self.now),reconciliation_id='e'*64,now=self.now)
 def test_invalid_timestamp_still_denied(self):
  for t in (None,'expired',self.now.replace(tzinfo=None)):
   with self.assertRaises((ValueError,TypeError,AttributeError)):self.plan(replace(self.o,read_expires=t))
 def test_no_truthy_mode(self):
  for mode in (1,'true',None):
   with self.assertRaises(ValueError):self.plan(mode=mode)
 def test_all_integrity_assertions_still_required(self):
  for key in q.ASSERTIONS:
   with self.assertRaises(ValueError):self.plan(replace(self.o,assertions=self.o.assertions-{key}))
 def test_state_readiness_create_and_live_attempt_still_denied(self):
  for o in (replace(self.o,create_enabled=True),replace(self.o,fence=replace(self.o.fence,state='RUNNING')),replace(self.o,fence=replace(self.o.fence,readiness=self.now)),replace(self.o,fence=replace(self.o.fence,maintenance_until=self.now+timedelta(seconds=1)))):
   with self.assertRaises(ValueError):self.plan(o)
 def test_sql_unchanged_between_modes(self):
  self.assertEqual(self.plan(mode=True).sql,self.plan(mode=False).sql)
  self.assertEqual(self.plan(mode=True).params,self.plan(mode=False).params)
 def test_concrete_requires_consumed_grant_and_explicit_policy(self):
  c=object.__new__(ConcreteCustody);c.grant=None;c.id=None
  with self.assertRaises(ValueError):c.allows_historical_access_expiry()
  c.id='e'*64;c.grant=({},'actor',self.now);self.assertFalse(c.allows_historical_access_expiry())
  c.grant=({'access_expiry_policy':'historical_integrity_only'},'actor',self.now);self.assertTrue(c.allows_historical_access_expiry())
 def test_abstract_default_remains_strict(self):
  self.assertFalse(AdministrativeCustody.allows_historical_access_expiry(None))

class GrantExpiryPolicy(unittest.TestCase):
 def grant(self,policy='historical_integrity_only',revoked=False):
  from types import SimpleNamespace
  from datetime import datetime,timezone
  from unittest.mock import patch
  from concrete_custody import implementation_digest
  c=object.__new__(ConcreteCustody);now=datetime.now(timezone.utc);c.code=implementation_digest()
  c.wiring=SimpleNamespace(reader=SimpleNamespace(fields={'clinic_id':'fixture'}),run_id='run',custodian_nonce='b'*64,read_hash=b'g'*32)
  p=dict(action='CLOSE_UNKNOWN_ONLY',group=(b'g'*32).hex(),clinic='fixture',run='run',generation=2,owner='a'*64,custodian='b'*64,old_claim='c'*64,preimage_sha256='d'*64,implementation_sha256=c.code,render_owner='fixture',worker_service='worker',web_service='web',read_evidence='1'*64,archive_evidence='2'*64)
  if policy is not None:p['access_expiry_policy']=policy
  class Cur:
   def __init__(self):self.rows=iter([(p,'operator',now+timedelta(seconds=60),revoked),(now,)])
   def execute(self,*a):pass
   def fetchone(self):return next(self.rows)
  with patch.object(c,'_identity'):return c._grant(Cur(),'e'*64)
 def test_exact_policy_authority_allowed(self):self.assertEqual(self.grant()[0]['access_expiry_policy'],'historical_integrity_only')
 def test_legacy_authority_no_optin(self):self.assertNotIn('access_expiry_policy',self.grant(None)[0])
 def test_unknown_or_boolean_policy_rejected(self):
  for policy in (True,'allow_refresh','ignore_integrity',''):
   with self.assertRaises(ValueError):self.grant(policy)
 def test_revoked_policy_authority_rejected(self):
  with self.assertRaises(ValueError):self.grant(revoked=True)

class AdapterExpiryBoundary(unittest.TestCase):
 def run_case(self,mode=True,failure=None):
  from test_transactional_adapter import DB,Custody
  from transactional_adapter import QuarantineAdapter
  d=DB();d.o=replace(d.o,read_expires=d.now-timedelta(days=1),write_expires=d.now-timedelta(days=1));d.fail=failure
  class ExplicitCustody(Custody):
   def allows_historical_access_expiry(self):return mode
  r=QuarantineAdapter(ExplicitCustody(d)).close_once('e'*64)
  return d,r
 def test_explicit_custody_flow_closes_only(self):
  d,r=self.run_case();self.assertEqual(r.status,'CLOSED_QUARANTINED_NOT_OPERATIONAL');self.assertEqual(d.fence.state,'CLOSED');self.assertFalse(r.operational);self.assertFalse(r.retry_allowed)
 def test_default_denies_expired_before_mutation(self):
  d,r=self.run_case(False);self.assertEqual(r.status,'HELD_REJECTED_NO_RETRY');self.assertEqual(d.commits,0);self.assertNotIn('cas_audit',d.events)
 def test_preimage_failure_precedes_expiry_exception(self):
  d,r=self.run_case(failure='approval_mismatch');self.assertEqual(r.status,'HELD_REJECTED_NO_RETRY');self.assertNotIn('cas_audit',d.events)
 def test_lost_ack_remains_uncertain_no_readback(self):
  d,r=self.run_case(failure='commit');self.assertEqual(r.status,'HELD_UNCERTAIN_NO_RETRY');self.assertNotIn('readback',d.events);self.assertFalse(r.retry_allowed)
if __name__=='__main__':unittest.main()
