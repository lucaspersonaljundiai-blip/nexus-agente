"""PG18-only migration rehearsal; synthetic approval records and no provider."""
import unittest,json
from datetime import timedelta
import rehearse_private_approval_structure as private
acl=private.acl
PATH=private.HERE/'activation/CURRENT_TARGET_SHORT_CUSTODY_REVIEW_ONLY.sql'
class ShortStructure(unittest.TestCase):
    def setUp(self):
        acl.reset();self.source=PATH.read_text().replace("'nexus_whatsapp_inbox_teste'","'nexus_test'").replace("'nexus_inbox_teste'","'fixture_private_owner'").replace('NOT COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false)','false')
    def apply(self,commit=True):
        return private.execute(self.source.replace('ROLLBACK;','COMMIT;') if commit else self.source)
    def test_default_rollback_keeps_original_constraint(self):
        self.assertEqual(self.apply(False).returncode,0)
        with acl.owner() as c:self.assertEqual(c.execute("SELECT count(*) FROM pg_constraint WHERE conrelid='nexus_pilot_refresh_v1.private_approvals'::regclass AND conname='approved_finite_run_duration'").fetchone(),(0,))
    def test_short_and_legacy_durations_allowed_arbitrary_refused(self):
        r=self.apply();self.assertEqual(r.returncode,0,r.stderr)
        for seconds in (300,7200,301):
            with self.subTest(seconds=seconds):
                if seconds in (300,7200):self.seed(seconds)
                else:
                    with self.assertRaises(private.psycopg.errors.CheckViolation):self.seed(seconds)
    def test_runtime_acl_and_existing_functions_are_unchanged(self):
        before=private.snapshot();self.assertEqual(self.apply().returncode,0)
        self.assertEqual(private.snapshot(),before)
    def test_reapplication_refused(self):
        self.assertEqual(self.apply().returncode,0);self.assertNotEqual(self.apply().returncode,0)
    def test_explicit_short_window_replacement_keeps_history(self):
        from nexus_adaptacao.family_pilot_window import replace_closed_window
        with acl.owner() as c:
            n=c.execute('SELECT clock_timestamp()').fetchone()[0]
            old_open=n-timedelta(minutes=10);old_close=n-timedelta(minutes=5)
            acl.insert(c,'public.nexus_family_pilot_window',dict(clinic_id=acl.CLINIC,opens_at=old_open,closes_at=old_close,duration_seconds=300))
            result=replace_closed_window(c.cursor(),acl.CLINIC,run_id='short-fixture-00001',expected_opens_at=old_open,expected_closes_at=old_close,expected_run_id=None,starts_at=n+timedelta(minutes=1),actor_id='fixture-owner',approval_id='fixture-reviewed',reason='fixture-only',approval_expires_at=n+timedelta(minutes=5),duration_seconds=300)
            self.assertEqual(result['duration_seconds'],300)
            self.assertEqual(c.execute('SELECT count(*) FROM public.nexus_family_pilot_window_history').fetchone(),(2,))
    def seed(self,seconds):
        with acl.owner() as c:
            n=c.execute('SELECT clock_timestamp()').fetchone()[0];end=n+timedelta(seconds=seconds)
            acl.insert(c,'nexus_pilot_refresh_v1.private_approvals',dict(group_id=bytes([seconds%256])*32,run_id='fixture-'+str(seconds),custodian_nonce='a'*64,reference='fixture',policy_binding_hash=b'p'*32,read_binding_hash=bytes([seconds%256])*32,write_binding_hash=b'w'*32,valid_from=n,approved_until=end,run_opens_at=n,run_closes_at=end,source_ref='fixture',config_revision=1,config_digest='fixture',approved_by='fixture',code_hash='b'*64,deployment_ref='fixture',minimum_policy_revision=1,scope_revision=1,policy_ref='fixture',consent_ref='fixture',authority_valid_until=end+timedelta(seconds=90)))
    def test_existing_approval_blocks_migration(self):
        private.seed();self.assertNotEqual(self.apply().returncode,0)
    def test_margin_stays_enforced(self):
        self.assertEqual(self.apply().returncode,0)
        self.seed(300)
        with self.assertRaises(private.psycopg.errors.CheckViolation),acl.owner() as c:c.execute("UPDATE nexus_pilot_refresh_v1.private_approvals SET authority_valid_until=run_closes_at+interval '60 seconds'")

def run():
    r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ShortStructure))
    print('SHORT_CUSTODY_STRUCTURE_RESULT '+json.dumps(dict(tests=r.testsRun,failures=len(r.failures),errors=len(r.errors),connected_execution=False)))
    return 0 if r.wasSuccessful() else 1
