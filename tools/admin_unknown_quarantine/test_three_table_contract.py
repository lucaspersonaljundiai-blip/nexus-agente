"""Offline contract checks, not a substitute for PostgreSQL enforcement tests."""
import ast,re,unittest
from pathlib import Path
import quarantine_plan
ROOT=Path(__file__).parent
class ThreeTableContract(unittest.TestCase):
 def test_exactly_three_physical_tables_and_no_compatibility_views(self):
  paths=list(ROOT.glob('*REVIEW_ONLY.sql'));self.assertEqual([p.name for p in paths],['administrative_REVIEW_ONLY.sql'])
  sql=paths[0].read_text()
  self.assertEqual(re.findall(r'CREATE TABLE ([a-z_0-9.]+)',sql),['nexus_admin_recovery_v1.authorities','nexus_admin_recovery_v1.attempts','nexus_admin_recovery_v1.audit'])
  self.assertNotIn('CREATE VIEW',sql);self.assertNotRegex(sql,r'(?m)^GRANT ');self.assertTrue(sql.rstrip().endswith('ROLLBACK;'))
 def test_typed_composite_keys_and_no_null_check_escape(self):
  sql=(ROOT/'administrative_REVIEW_ONLY.sql').read_text()
  for guard in ['FOREIGN KEY(authority_id,purpose)','FOREIGN KEY(authority_id,purpose,phase)','FOREIGN KEY(closure_id,closure_purpose,closure_phase)','FOREIGN KEY(successor_id,successor_purpose,successor_phase)','ELSE false END) IS TRUE','attempts_no_truncate','audit_no_truncate','successor_old_once','successor_new_once','activation_phase_once']:
   self.assertIn(guard,sql)
 def test_close_atomic_sql_uses_typed_receipt_and_original_fence_cas(self):
  source=(ROOT/'quarantine_plan.py').read_text()
  self.assertIn('INSERT INTO nexus_admin_recovery_v1.audit',source)
  self.assertNotIn('nexus_pilot_refresh_v1.quarantine_',source)
  self.assertIn("q.purpose='CLOSE_UNKNOWN_ONLY' AND q.phase='close'",source)
  self.assertIn("'CLOSE_UNKNOWN_ONLY','close'",source)
  self.assertIn("f.state='UNKNOWN'",source)
  self.assertNotIn('UPDATE nexus_pilot_refresh_v1.execution_claims',source)
 def test_close_admin_reads_are_purpose_and_phase_bound(self):
  source=(ROOT/'concrete_custody.py').read_text();ast.parse(source)
  self.assertNotIn('nexus_pilot_refresh_v1.quarantine_',source)
  self.assertIn("WHERE authority_id=%s AND purpose='CLOSE_UNKNOWN_ONLY' FOR SHARE",source)
  self.assertIn("WHERE authority_id=%s AND purpose='CLOSE_UNKNOWN_ONLY' AND phase='close'",source)
 def test_original_custodian_sources_still_hash_identical(self):
  import os
  from verify_runtime62 import verify
  root=os.environ.get('NEXUS_QUARANTINE_SOURCE_ROOT')
  if not root:self.skipTest('explicit exact runtime source root not configured')
  self.assertTrue(verify(root))
