"""Acceptance checks for a rollback-only connected rehearsal, fixture execution only."""
import hashlib
import json
import re
import unittest
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch
import rehearse_private_approval_structure as private
from rehearse_current_runtime_acl import replay

acl = private.acl
PROPOSAL = private.HERE/'activation/CURRENT_TARGET_CONNECTED_REHEARSAL_ROLLBACK_ONLY.sql'
CONCURRENCY_METRICS={}

def fixture(source):
    if re.search(r'(?m)^COMMIT\s*;',source) or len(re.findall(r'(?m)^BEGIN;',source))!=1:
        raise PermissionError('One rollback-only transaction required')
    if not re.search(r'ROLLBACK;\n(?:--[^\n]*\n)*SET search_path=pg_catalog;\nWITH tables AS \(',source) or not source.rstrip().endswith('\\endif'):
        raise PermissionError('Required rollback followed by catalog verification')
    replacements={"'nexus_whatsapp_inbox_teste'":"'nexus_test'","'nexus_inbox_teste'":"'fixture_private_owner'","COALESCE((SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()),false)":f"(current_setting('server_version_num')::int={acl.FIXTURE_VERSION})",'AND (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid())':f"AND current_setting('server_version_num')::int={acl.FIXTURE_VERSION}","'nexus-piloto'":"'clinic'"}
    for old,new in replacements.items():
        if old not in source:
            raise PermissionError('Missing explicit fixture identity/transport binding')
        source=source.replace(old,new)
    return source

class RollbackBundleCases(unittest.TestCase):
    def setUp(self):
        if acl.FIXTURE_VERSION < 180000:
            raise PermissionError('Native PostgreSQL18 required for connected bundle rehearsal')
        private.PrivateStructureCases.setUp(self)
        self.source = PROPOSAL.read_text()
    def check_unchanged(self, before):
        self.assertEqual(private.snapshot(),before)
        self.assertFalse(private.exists())
    def test_01_complete_bundle_validates_then_rolls_back(self):
        before = private.snapshot()
        result = private.execute(fixture(self.source))
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('CONNECTED_REHEARSAL_ROLLBACK_VERIFIED',result.stdout)
        self.check_unchanged(before)
    def test_02_active_window_refused_before_structure_creation(self):
        acl.scope_seed()
        before = private.snapshot()
        result = private.execute(fixture(self.source))
        self.assertNotEqual(result.returncode,0)
        self.assertIn('CONNECTED_REHEARSAL_REQUIRES_INACTIVE_TEST',result.stdout)
        self.assertNotIn('CONNECTED_REHEARSAL_ROLLBACK_VERIFIED',result.stdout)
        self.check_unchanged(before)
    def test_03_final_guard_failure_rolls_back_both_parts(self):
        before = private.snapshot()
        text = fixture(self.source)
        marker = '-- FINAL_CATALOG_GUARD:'
        self.assertEqual(text.count(marker),1)
        text = text.replace(marker,'ALTER TABLE public.nexus_family_pilot_audit DISABLE ROW LEVEL SECURITY;\n'+marker)
        result = private.execute(text)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('FINAL_CATALOG_GUARD_FAILED',result.stdout)
        self.assertNotIn('CONNECTED_REHEARSAL_ROLLBACK_VERIFIED',result.stdout)
        self.check_unchanged(before)
    def test_04_catalog_only_wrapper_search_path_preserves_fingerprint(self):
        before=private.snapshot()
        result=private.execute(fixture(self.source),client_options='-c search_path=pg_catalog')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('CONNECTED_REHEARSAL_ROLLBACK_VERIFIED',result.stdout)
        self.check_unchanged(before)
    def test_05_seven_half_open_window_boundaries_in_postgresql(self):
        # Fixed reference time makes the exact +30s boundary reproducible.
        with acl.owner() as connection:
            cases=[('ended',-120,-1,False),('active',-15,120,True),('plus1',1,120,True),('plus15',15,120,True),('plus29',29,120,True),('plus30',30,120,False),('plus31',31,120,False)]
            for name,opens,closes,overlap in cases:
                with self.subTest(window=name):
                    actual=connection.execute("WITH anchor AS (SELECT timestamptz '2026-11-14 12:00:00+00' AS now) SELECT now+%s*INTERVAL '1 second'<now+INTERVAL '30 seconds' AND now+%s*INTERVAL '1 second'>now FROM anchor",(opens,closes)).fetchone()
                    self.assertEqual(actual,(overlap,))
    def test_06_imminent_window_refused_before_exclusive_lock(self):
        with acl.owner() as connection:
            now=connection.execute('SELECT clock_timestamp()').fetchone()[0]
            acl.insert(connection,'public.nexus_family_pilot_window',dict(clinic_id=acl.CLINIC,opens_at=now+timedelta(seconds=15),closes_at=now+timedelta(seconds=15,hours=2),duration_seconds=7200))
        before=private.snapshot()
        # A second session holds a reader lock on a target. A NOWAIT lock attempt
        # would error differently; the new quiet guard must refuse before that.
        with acl.owner() as reader:
            reader.execute('SELECT count(*) FROM morpheus_changes_v1.bookings')
            start=time.monotonic()
            result=private.execute(fixture(self.source))
            elapsed=time.monotonic()-start
            self.assertNotEqual(result.returncode,0)
            self.assertIn('CONNECTED_REHEARSAL_PRELOCK_WINDOW_REFUSED',result.stdout)
            self.assertLess(elapsed,2)
        CONCURRENCY_METRICS['imminent_refusal_seconds']=elapsed
        self.check_unchanged(before)
    def test_07_concurrent_select_wait_is_bounded_and_locks_release(self):
        before=private.snapshot()
        text=fixture(self.source)
        # Fixture-only delay exposes the actual AccessExclusive interval to a
        # second SELECT. It is never written into the connected SQL artifact.
        needle=' IN ACCESS EXCLUSIVE MODE NOWAIT;'
        self.assertEqual(text.count(needle),1)
        text=text.replace(needle,needle+'\nSELECT pg_sleep(0.30);',1)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(private.execute,text)
            deadline=time.monotonic()+5
            seen=None
            while time.monotonic()<deadline and not future.done():
                with acl.conn() as observer:
                    held=observer.execute("SELECT EXISTS(SELECT 1 FROM pg_locks WHERE relation='morpheus_changes_v1.bookings'::regclass AND mode='AccessExclusiveLock' AND granted)").fetchone()[0]
                if held:
                    seen=time.monotonic()
                    break
                time.sleep(.01)
            self.assertIsNotNone(seen,'Did not observe the fixture exclusive lock')
            start=time.monotonic()
            with acl.owner() as reader:
                reader.execute("SET LOCAL statement_timeout='2s'")
                self.assertEqual(reader.execute('SELECT count(*) FROM morpheus_changes_v1.bookings').fetchone(),(0,))
            latency=time.monotonic()-start
            result=future.result(timeout=5)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('CONNECTED_REHEARSAL_ROLLBACK_VERIFIED',result.stdout)
            self.assertLess(latency,2)
            with acl.conn() as observer:
                self.assertEqual(observer.execute("SELECT count(*) FROM pg_locks WHERE relation='morpheus_changes_v1.bookings'::regclass AND mode='AccessExclusiveLock' AND granted").fetchone(),(0,))
            CONCURRENCY_METRICS.update(select_wait_seconds=latency,observed_lock_until_completion_seconds=time.monotonic()-seen,fixture_only_sleep_seconds=.30)
        self.check_unchanged(before)
    def test_08_window_changed_between_precheck_and_lock_is_refused(self):
        before=private.snapshot()
        text=fixture(self.source)
        marker='LOCK TABLE morpheus_changes_v1.applied_events'
        self.assertEqual(text.count(marker),1)
        text=text.replace(marker,'SELECT pg_sleep(0.30);\n'+marker,1)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(private.execute,text)
            deadline=time.monotonic()+5
            observed=False
            while time.monotonic()<deadline and not future.done():
                with acl.conn() as observer:
                    observed=observer.execute("SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE usename=%s AND wait_event='PgSleep')",(acl.OWNER,)).fetchone()[0]
                if observed:break
                time.sleep(.01)
            self.assertTrue(observed,'Did not observe pre-lock fixture pause')
            with acl.owner() as writer:
                now=writer.execute('SELECT clock_timestamp()').fetchone()[0]
                acl.insert(writer,'public.nexus_family_pilot_window',dict(clinic_id=acl.CLINIC,opens_at=now,closes_at=now+timedelta(hours=2),duration_seconds=7200))
            result=future.result(timeout=5)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('CONNECTED_REHEARSAL_REQUIRES_INACTIVE_TEST',result.stdout)
            self.assertNotIn('CONNECTED_REHEARSAL_PRELOCK_WINDOW_REFUSED',result.stdout)
            self.assertNotIn('CONNECTED_REHEARSAL_ROLLBACK_VERIFIED',result.stdout)
        self.check_unchanged(before)
    def install_fixture(self):
        source=(private.HERE/'activation/CURRENT_TARGET_EMPTY_PRIVATE_STRUCTURE_INSTALL_PROPOSAL.sql').read_text()
        self.assertEqual(len(re.findall(r'(?m)^COMMIT;',source)),1)
        replacements={"'nexus_whatsapp_inbox_teste'":"'nexus_test'","'nexus_inbox_teste'":"'fixture_private_owner'","COALESCE((SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()),false)":f"(current_setting('server_version_num')::int={acl.FIXTURE_VERSION})"}
        for old,new in replacements.items():
            self.assertIn(old,source)
            source=source.replace(old,new)
        return source
    def test_09_empty_private_install_commits_and_verifies(self):
        result=private.execute(self.install_fixture())
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('CONNECTED_EMPTY_PRIVATE_STRUCTURE_COMMITTED_VERIFIED',result.stdout)
        self.assertTrue(private.exists())
        with acl.owner() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.private_approvals').fetchone(),(0,))
            self.assertEqual(connection.execute("SELECT has_table_privilege(%s,'nexus_pilot_refresh_v1.private_approvals','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')",(acl.ROLE,)).fetchone(),(False,))
    def test_10_private_install_refuses_imminent_window(self):
        with acl.owner() as connection:
            now=connection.execute('SELECT clock_timestamp()').fetchone()[0]
            acl.insert(connection,'public.nexus_family_pilot_window',dict(clinic_id=acl.CLINIC,opens_at=now+timedelta(seconds=15),closes_at=now+timedelta(hours=2,seconds=15),duration_seconds=7200))
        before=private.snapshot()
        result=private.execute(self.install_fixture())
        self.assertNotEqual(result.returncode,0)
        self.assertIn('PRIVATE_STRUCTURE_INSTALL_REQUIRES_QUIET_TEST',result.stdout)
        self.check_unchanged(before)
    def test_11_private_install_wrong_principal_does_not_create(self):
        before=private.snapshot()
        self.assertNotEqual(private.execute(self.install_fixture(),user='agent').returncode,0)
        self.check_unchanged(before)
    def test_12_private_install_existing_approval_not_replaced(self):
        source=self.install_fixture()
        self.assertEqual(private.execute(source).returncode,0)
        private.seed()
        before=private.snapshot()
        self.assertNotEqual(private.execute(source).returncode,0)
        self.assertEqual(private.snapshot(),before)
        with acl.owner() as connection:
            self.assertEqual(connection.execute('SELECT read_authorized,write_authorized FROM nexus_pilot_refresh_v1.private_approvals').fetchone(),(False,False))
    def test_13_postcommit_ack_failure_must_not_be_treated_as_rollback(self):
        source=self.install_fixture()
        marker='COMMIT;\n-- A separate read-only transaction'
        self.assertEqual(source.count(marker),1)
        source=source.replace(marker,'COMMIT;\nSELECT 1/0 AS fixture_postcommit_ack_failure;\n-- A separate read-only transaction',1)
        result=private.execute(source)
        self.assertNotEqual(result.returncode,0)
        self.assertNotIn('CONNECTED_EMPTY_PRIVATE_STRUCTURE_COMMITTED_VERIFIED',result.stdout)
        # Separate connection proves commit persisted despite failed verifier.
        # The real executor reports uncertain state and never retries.
        self.assertTrue(private.exists())

def run():
    acl.acknowledge()
    with acl.conn() as connection:
        print('Disposable identity:',acl.validate(connection),flush=True)
    receipt = json.loads((private.ROOT/'docs/evidence/integrated-runtime-acl-audit-20261114.json').read_text())
    with patch.object(acl,'baseline',lambda: replay(acl,receipt['relations'],{})):
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(RollbackBundleCases))
    print('ROLLBACK_BUNDLE_FIXTURE_RESULT '+json.dumps({'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'skips':len(result.skipped),'bundle_sha256':hashlib.sha256(PROPOSAL.read_bytes()).hexdigest(),'connected_execution':False,'approval_requested_only':True,'concurrency_metrics':CONCURRENCY_METRICS}),flush=True)
    return 0 if result.wasSuccessful() else 1
