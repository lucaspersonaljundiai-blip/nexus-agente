"""Offline blocked-only coordinator; real guards, synthetic provider/SQL."""
import unittest
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch,Mock
from types import SimpleNamespace
from maintenance import maintain
from test_maintenance import FakePorts
import test_fenced_refresh as fenced_fixture
from fenced_maintenance import run_once
from concrete_wiring import PrivateRuntimeWiring
class Core(unittest.TestCase):
 def setUp(self):
  p=patch('socket.socket',side_effect=AssertionError('no network'));p.start();self.addCleanup(p.stop)
 def ports(self):
  p=FakePorts();p.policy=replace(p.policy,create_authorized=False);return p
 def test_two_renewals_preserve_policy_and_no_cas(self):
  p=self.ports();original=p.policy;r=maintain(p,keep_create_disabled=True)
  self.assertEqual(r.status,'RENEWED_CREATE_DISABLED');self.assertEqual(p.policy,original);self.assertEqual(p.cas_count,0);self.assertEqual(p.log,['pause','renew_read','renew_write']);self.assertTrue(p.held and p.paused)
 def test_invalid_mode_or_enabled_create_never_renews(self):
  for mode in ('true',1,None):
   p=self.ports();self.assertEqual(maintain(p,keep_create_disabled=mode).status,'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(p.log,[])
  p=FakePorts();self.assertEqual(maintain(p,keep_create_disabled=True).stage,'precheck');self.assertEqual(p.log,['pause'])
 def test_existing_default_does_not_accept_false(self):self.assertEqual(maintain(self.ports()).status,'RECONCILIATION_REQUIRED_NO_RETRY')
 def test_no_renewal_keeps_blocked(self):
  p=self.ports();p.credentials={k:replace(v,expires_at=p.time+timedelta(hours=1)) for k,v in p.credentials.items()}
  self.assertEqual(maintain(p,keep_create_disabled=True).status,'NO_RENEWAL_NEEDED_CREATE_DISABLED');self.assertEqual(p.log,['pause'])
 def test_uncertain_first_renewal_no_second_or_restore(self):
  p=self.ports();p.unknown_kind='read';r=maintain(p,keep_create_disabled=True)
  self.assertEqual(r.status,'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(r.category,'PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY');self.assertEqual(p.log,['pause','renew_read']);self.assertFalse(p.credentials['read'].lock_absent);self.assertFalse(p.policy.create_authorized)
 def test_uncertain_second_renewal_preserves_partial_state_without_restore(self):
  p=self.ports();p.unknown_kind='write';r=maintain(p,keep_create_disabled=True)
  self.assertEqual(r.status,'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(r.stage,'renew_write');self.assertEqual(p.log,['pause','renew_read','renew_write']);self.assertFalse(p.credentials['write'].lock_absent);self.assertTrue(p.credentials['read'].expires_at>p.time);self.assertEqual(p.cas_count,0);self.assertFalse(p.policy.create_authorized)
 def test_drift_after_first_renewal_stops_before_second(self):
  p=self.ports();p.after_renew=lambda p,k:setattr(p,'policy',replace(p.policy,revision=p.policy.revision+1))
  self.assertEqual(maintain(p,keep_create_disabled=True).status,'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(p.log,['pause','renew_read'])
class Coordinator(unittest.TestCase):
 def setUp(self):
  self.f=fenced_fixture.IntegrationTests('runTest');self.f.setUp()
  self.f.snapshot=replace(self.f.snapshot,policy=replace(self.f.snapshot.policy,create_authorized=False))
  self.args=self.f.args();self.args.update(enabled=True,keep_create_disabled=True,verify_blocked_current=lambda cur,a:True)
 def test_blocked_success_no_heartbeat(self):
  r=run_once(**self.args)
  self.assertEqual(r['status'],'CREATE_DISABLED_NOT_READY');self.assertFalse(r['ready']);self.assertFalse(r['create_enabled']);self.assertEqual(self.f.gate.calls,['pause','drain','claim','resume']);self.assertEqual(self.f.conn.commits,0)
 def test_no_verifier_no_gate_action(self):
  self.args['verify_blocked_current']=None
  with self.assertRaises(PermissionError):run_once(**self.args)
  self.assertEqual(self.f.gate.calls,[])
 def test_final_verifier_failure_no_readiness(self):
  self.args['verify_blocked_current']=lambda cur,a:False
  r=run_once(**self.args);self.assertEqual(r['status'],'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(r['stage'],'fence_finalize_blocked');self.assertNotIn('heartbeat',self.f.gate.calls)
 def test_lost_resume_ack_never_attests_or_retries(self):
  self.f.gate.resume=Mock(side_effect=TimeoutError())
  r=run_once(**self.args);self.assertEqual(r['status'],'RECONCILIATION_REQUIRED_NO_RETRY');self.f.gate.resume.assert_called_once();self.assertEqual(self.f.gate.calls,['pause','drain','claim','unknown'])
class Verifiers(unittest.TestCase):
 def test_blocked_and_ready_verifiers_are_not_interchangeable(self):
  from test_adapters import fixture
  snap=fixture();now=snap.read.expires_at-timedelta(minutes=10)
  w=object.__new__(PrivateRuntimeWiring);w.live_check=SimpleNamespace(inspect_journals=lambda c:None);w._capture=lambda c,a:snap
  cur=Mock();cur.fetchone.return_value=(now,)
  self.assertTrue(w.verify_current(cur,None))
  with self.assertRaises(PermissionError):w.verify_current_create_disabled(cur,None)
  snap=replace(snap,policy=replace(snap.policy,create_authorized=False));self.assertTrue(w.verify_current_create_disabled(cur,None))
  with self.assertRaises(PermissionError):w.verify_current(cur,None)
  cur.fetchone.return_value=(snap.read.expires_at,)
  with self.assertRaises(PermissionError):w.verify_current_create_disabled(cur,None)

class EntryClaims(unittest.TestCase):
 def source(self,db):
  import test_worker_single_execution as f
  source=f.ClaimTests('runTest');w=source.source(db);self.addCleanup(source.doCleanups)
  return w
 def test_claim_ack_before_blocked_entry_and_restart_denied(self):
  from test_worker_single_execution import Database
  db=Database();f=self.source(db)
  def run(**kw):
   self.assertIsNotNone(db.claim);self.assertEqual(db.events[-1],'commit');self.assertTrue(kw['keep_create_disabled']);self.assertEqual(kw['verify_blocked_current'],f.w.verify_current_create_disabled)
   return {'status':'CREATE_DISABLED_NOT_READY'}
  with patch('fenced_maintenance.run_once',side_effect=run) as fn:
   self.assertEqual(f.w.run_create_disabled(enabled=True)['status'],'CREATE_DISABLED_NOT_READY')
   self.assertEqual(self.source(db).w.run_create_disabled(enabled=True)['stage'],'claim_execution');fn.assert_called_once()
 def test_old_consumed_claim_never_enters(self):
  from test_worker_single_execution import Database
  db=Database();db.claim='old-immutable-claim';f=self.source(db)
  with patch('fenced_maintenance.run_once') as fn:
   self.assertEqual(f.w.run_create_disabled(enabled=True)['stage'],'claim_execution');fn.assert_not_called()
  self.assertEqual(db.claim,'old-immutable-claim');self.assertEqual(db.commits,0)
 def test_lost_claim_ack_never_enters_even_after_restart(self):
  from test_worker_single_execution import Database
  db=Database();db.lost_ack=True;f=self.source(db)
  with patch('fenced_maintenance.run_once') as fn:
   self.assertEqual(f.w.run_create_disabled(enabled=True)['stage'],'claim_execution')
   db.lost_ack=False;self.assertEqual(self.source(db).w.run_create_disabled(enabled=True)['stage'],'claim_execution');fn.assert_not_called()
  self.assertIsNotNone(db.claim);self.assertEqual(db.commits,1)
 def test_entry_default_off_no_claim(self):
  from test_worker_single_execution import Database
  db=Database();f=self.source(db)
  with self.assertRaises(PermissionError):f.w.run_create_disabled()
  self.assertIsNone(db.claim);self.assertEqual(db.events,[])
