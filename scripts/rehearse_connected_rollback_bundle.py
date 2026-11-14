"""Acceptance checks for a rollback-only connected rehearsal, fixture execution only."""
import hashlib
import json
import re
import unittest
from unittest.mock import patch
import rehearse_private_approval_structure as private
from rehearse_current_runtime_acl import replay

acl = private.acl
PROPOSAL = private.HERE/'activation/CURRENT_TARGET_CONNECTED_REHEARSAL_ROLLBACK_ONLY.sql'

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

def run():
    acl.acknowledge()
    with acl.conn() as connection:
        print('Disposable identity:',acl.validate(connection),flush=True)
    receipt = json.loads((private.ROOT/'docs/evidence/integrated-runtime-acl-audit-20261114.json').read_text())
    with patch.object(acl,'baseline',lambda: replay(acl,receipt['relations'],{})):
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(RollbackBundleCases))
    print('ROLLBACK_BUNDLE_FIXTURE_RESULT '+json.dumps({'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'skips':len(result.skipped),'bundle_sha256':hashlib.sha256(PROPOSAL.read_bytes()).hexdigest(),'connected_execution':False,'approval_requested_only':True}),flush=True)
    return 0 if result.wasSuccessful() else 1
