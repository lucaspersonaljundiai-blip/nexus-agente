import unittest
from unittest.mock import patch
from datetime import timedelta
import safe_diagnostics as d
import test_sanitized_stage as harness
from maintenance import maintain
from test_maintenance import FakePorts
from nexus_adaptacao.pilot_refresh_fence_pg import MaintenanceDeadlineExceeded,FenceUnavailable,PostgresPilotRefreshFence
import test_pilot_refresh_fence as gate_fixture
class Tests(unittest.TestCase):
 def test_details_survive_actual_finite_loop_and_worker(self):
  fields={'category':next(iter(d.CATEGORIES)),'reason':'maintenance_deadline_exceeded','cycle_elapsed_ms':61000}
  value,calls=harness.finite(None,'renew_write',fields)
  for k,v in fields.items():self.assertEqual(value[k],v)
  self.assertEqual(calls,['snapshot','one_attempt'])
  self.assertNotIn('MUST_NOT_ESCAPE',harness.worker(value))
 def test_unknown_fields_filtered_at_finite_boundary(self):
  value,_=harness.finite(None,'renew_read',{'category':'MUST_NOT_ESCAPE','reason':{},'cycle_elapsed_ms':True})
  self.assertNotIn('category',value);self.assertNotIn('reason',value);self.assertNotIn('cycle_elapsed_ms',value)
 def test_mark_unknown_failure_preserves_first_failure_without_retry(self):
  import test_fenced_refresh as fixture
  import fenced_maintenance as fm
  from maintenance import Result
  f=fixture.IntegrationTests();f.setUp();cat='PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY'
  with patch.object(fm,'maintain',return_value=Result('RECONCILIATION_REQUIRED_NO_RETRY','renew_read',category=cat)),patch.object(f.gate,'mark_unknown',side_effect=RuntimeError('secret')) as mark:
   result=fm.run_once(**f.args(),enabled=True)
  self.assertEqual(result['stage'],'renew_read');self.assertEqual(result['category'],cat)
  self.assertEqual(mark.call_count,1);self.assertNotIn('resume',f.gate.calls);self.assertNotIn('heartbeat',f.gate.calls)
 def test_reconciliation_deadline_does_not_replace_uncategorized_first_failure(self):
  import test_fenced_refresh as fixture
  import fenced_maintenance as fm
  from maintenance import Result
  f=fixture.IntegrationTests();f.setUp()
  with patch.object(fm,'maintain',return_value=Result('RECONCILIATION_REQUIRED_NO_RETRY','verify_both')),patch.object(f.gate,'mark_unknown',side_effect=MaintenanceDeadlineExceeded()) as mark:
   result=fm.run_once(**f.args(),enabled=True)
  self.assertEqual(result['stage'],'verify_both');self.assertNotIn('reason',result);self.assertNotIn('category',result)
  self.assertEqual(mark.call_count,1);self.assertNotIn('resume',f.gate.calls)
 def test_category_preserved_no_second_exchange_or_restore(self):
  p=FakePorts();p.unknown_kind='read';r=maintain(p)
  self.assertEqual(r.category,'PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY')
  self.assertEqual(r.stage,'renew_read');self.assertFalse(p.policy.create_authorized)
  self.assertNotIn('renew_write',p.log);self.assertNotIn('enable',p.log)
 def test_arbitrary_category_never_emitted(self):
  p=FakePorts();p.renew_once=lambda *args:'secret_token';r=maintain(p)
  self.assertEqual(r.category,'');self.assertNotIn('secret_token',harness.worker(dict(status=r.status,stage=r.stage,category=r.category)))
 def test_deadline_reason_survives_core(self):
  p=FakePorts();p.pause_and_drain=lambda:(_ for _ in ()).throw(MaintenanceDeadlineExceeded('secret'))
  r=maintain(p);self.assertEqual(r.reason,'maintenance_deadline_exceeded');self.assertEqual(r.stage,'pause_and_drain')
 def test_monotonic_duration_bounds(self):
  with patch.object(d.time,'monotonic',return_value=12.345):self.assertEqual(d.elapsed(10),{'cycle_elapsed_ms':2345})
  for value in (-1,float('inf'),float('nan'),90000):
   with patch.object(d.time,'monotonic',return_value=value):self.assertEqual(d.elapsed(0),{})
 def test_safe_fields_reject_bool_and_unknown(self):
  self.assertEqual(d.safe_fields({'cycle_elapsed_ms':True,'category':{'secret':1},'reason':'token','raw':'secret'}),{})
 def test_worker_diagnostic_allowlist(self):
  value=dict(status='RECONCILIATION_REQUIRED_NO_RETRY',stage='fence_resume',category=next(iter(d.CATEGORIES)),reason='maintenance_deadline_exceeded',cycle_elapsed_ms=61000,secret='MUST_NOT_ESCAPE')
  output=harness.worker(value)
  for key in ('category','reason','cycle_elapsed_ms'):self.assertIn(key,output)
  self.assertIn('fence_resume',output);self.assertNotIn('MUST_NOT_ESCAPE',output)
 def test_typed_deadline_preserved_by_real_gate_transaction(self):
  db=gate_fixture.Database();self.addCleanup(db.db.close)
  g=PostgresPilotRefreshFence(connect=lambda:db.connect('private'),principal='private',mode='maintenance',group_id=b'g'*32,clinic_id='clinic',run_id='run',enabled=True)
  owner='a'*64;g.pause(owner);db.now+=timedelta(seconds=61)
  with self.assertRaises(MaintenanceDeadlineExceeded):g.snapshot()
  self.assertEqual(db.db.execute('SELECT state FROM nexus_pilot_refresh_v1.fences').fetchone(),('DRAINING',))
 def test_generic_fence_error_not_mislabeled(self):
  self.assertEqual(d.reason(FenceUnavailable('secret')), '')
if __name__=='__main__':unittest.main()
