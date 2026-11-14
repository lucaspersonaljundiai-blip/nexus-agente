"""Real PostgreSQL fixture checks for an empty private approval structure.

Invoked by rehearse_current_runtime_acl.py --private-structure in a new cluster.
No arbitrary DSN, provider transport, connected database, or real approval input.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from datetime import timedelta
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT/'tools/twohour_pg_validation'
sys.path[:0] = [str(HERE),str(ROOT/'nexus_integrado'),str(HERE/'fullflow_fixture'),str(ROOT/'private_maintenance'),str(ROOT/'private_maintenance/supplied')]
import test_activation_acl_pg as acl
import psycopg

PROPOSAL = HERE/'activation/CURRENT_TARGET_PRIVATE_STRUCTURE_REVIEW_ONLY.sql'

def fixture_sql(source, commit=False):
    replacements = {"'nexus_whatsapp_inbox_teste'":"'nexus_test'", "'nexus_inbox_teste'":"'fixture_private_owner'", "COALESCE((SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()),false)":f"(current_setting('server_version_num')::int={acl.FIXTURE_VERSION})"}
    if acl.FIXTURE_VERSION==160015:
        replacements["current_setting('server_version_num')::int BETWEEN 180000 AND 189999"]="current_setting('server_version_num')::int=160015"
    for old,new in replacements.items():
        if old not in source:
            raise PermissionError('Missing exact private structure guard')
        source = source.replace(old,new)
    if not source.rstrip().endswith('ROLLBACK;'):
        raise PermissionError('Default rollback required')
    if commit:
        index = source.rfind('ROLLBACK;')
        source = source[:index]+'COMMIT;'+source[index+len('ROLLBACK;'):]
    return source

def execute(source, user=acl.OWNER, variables=False, client_options=''):
    with psycopg.connect(acl.DSN,user=user) as connection:
        acl.validate(connection,user)
    dsn = psycopg.conninfo.make_conninfo(acl.DSN,user=user,options=client_options)
    command = ['psql','-X','-q',dsn,'-v','ON_ERROR_STOP=1']
    if variables:
        command += ['-v','approved_clinic_id=clinic','-v','approved_run_id='+acl.RUN,'-v','approved_group_hex='+acl.GROUP.hex()]
    env = {key:value for key,value in os.environ.items() if not key.startswith('PG')}
    return subprocess.run(command,input=source,text=True,capture_output=True,env=env,timeout=35)

def snapshot():
    with acl.owner() as connection:
        acl.validate(connection,acl.OWNER)
        functions = connection.execute("SELECT proname,proowner,proacl::text,prosrc FROM pg_proc WHERE pronamespace='nexus_pilot_refresh_v1'::regnamespace ORDER BY proname").fetchall()
    return acl.catalog(),functions

def exists():
    with acl.owner() as connection:
        return connection.execute("SELECT to_regclass('nexus_pilot_refresh_v1.private_approvals') IS NOT NULL").fetchone()[0]

def seed():
    with acl.owner() as connection:
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
        row = dict(group_id=acl.GROUP,run_id=acl.RUN,custodian_nonce='a'*64,reference='fixture',policy_binding_hash=b'p'*32,read_binding_hash=acl.GROUP,write_binding_hash=b'w'*32,valid_from=now-timedelta(minutes=1),approved_until=now+timedelta(hours=2),run_opens_at=now,run_closes_at=now+timedelta(hours=2),source_ref='fixture',config_revision=1,config_digest='fixture',approved_by='fixture',code_hash='b'*64,deployment_ref='fixture',minimum_policy_revision=1,scope_revision=1,policy_ref='fixture',consent_ref='fixture',authority_valid_until=now+timedelta(hours=2,seconds=90))
        acl.insert(connection,'nexus_pilot_refresh_v1.private_approvals',row)

class PrivateStructureCases(unittest.TestCase):
    def setUp(self):
        acl.reset()
        with acl.owner() as connection:
            acl.validate(connection,acl.OWNER)
            connection.execute('DROP TABLE nexus_pilot_refresh_v1.private_approvals')
            connection.execute('DROP FUNCTION nexus_pilot_refresh_v1.keep_execution_claim()')
            connection.execute('DROP FUNCTION nexus_pilot_refresh_v1.deny_execution_claim_truncate()')
        self.source = PROPOSAL.read_text()
    def apply(self):
        result = execute(fixture_sql(self.source,True))
        self.assertEqual(result.returncode,0,result.stderr)
    def test_01_default_rollback_retains_exact_catalog(self):
        before = snapshot()
        result = execute(fixture_sql(self.source))
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertFalse(exists())
        self.assertEqual(snapshot(),before)
    def test_02_empty_owner_table_and_no_runtime_access(self):
        self.apply()
        with acl.owner() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.private_approvals').fetchone(),(0,))
            self.assertEqual(connection.execute("SELECT relowner=current_user::regrole FROM pg_class WHERE oid='nexus_pilot_refresh_v1.private_approvals'::regclass").fetchone(),(True,))
            self.assertEqual(connection.execute("SELECT has_table_privilege(%s,'nexus_pilot_refresh_v1.private_approvals','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),has_any_column_privilege(%s,'nexus_pilot_refresh_v1.private_approvals','SELECT,INSERT,UPDATE,REFERENCES')",(acl.ROLE,acl.ROLE)).fetchone(),(False,False))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege),acl.runtime() as connection:
            connection.execute('SELECT * FROM nexus_pilot_refresh_v1.private_approvals')
    def test_03_claim_is_write_once_and_cannot_delete_or_truncate(self):
        self.apply()
        seed()
        with acl.owner() as connection:
            self.assertEqual(connection.execute('SELECT read_authorized,write_authorized,execution_claim_nonce,execution_claimed_at FROM nexus_pilot_refresh_v1.private_approvals').fetchone(),(False,False,None,None))
            connection.execute("UPDATE nexus_pilot_refresh_v1.private_approvals SET execution_claim_nonce=%s,execution_claimed_at=clock_timestamp()",('c'*64,))
        for statement in ("UPDATE nexus_pilot_refresh_v1.private_approvals SET execution_claim_nonce=repeat('d',64)","UPDATE nexus_pilot_refresh_v1.private_approvals SET execution_claimed_at=clock_timestamp()","DELETE FROM nexus_pilot_refresh_v1.private_approvals","TRUNCATE nexus_pilot_refresh_v1.private_approvals"):
            with self.subTest(statement=statement),self.assertRaises(psycopg.Error),acl.owner() as connection:
                connection.execute(statement)
        with acl.owner() as connection:
            self.assertEqual(connection.execute('SELECT execution_claim_nonce FROM nexus_pilot_refresh_v1.private_approvals').fetchone(),('c'*64,))
    def test_04_wrong_principal_cannot_create_structure(self):
        before = snapshot()
        self.assertNotEqual(execute(fixture_sql(self.source,True),user='agent').returncode,0)
        self.assertEqual(snapshot(),before)
    def test_05_wrong_target_cannot_create_structure(self):
        before = snapshot()
        rendered = fixture_sql(self.source,True).replace("current_database()='nexus_test'","current_database()='wrong-fixture-target'")
        self.assertNotEqual(execute(rendered).returncode,0)
        self.assertEqual(snapshot(),before)
    def test_06_existing_structure_is_not_replaced(self):
        self.apply()
        seed()
        before = snapshot()
        self.assertNotEqual(execute(fixture_sql(self.source,True)).returncode,0)
        self.assertEqual(snapshot(),before)
        with acl.owner() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.private_approvals').fetchone(),(1,))
    def test_07_unsafe_default_acl_rolls_back_without_revoke(self):
        with acl.owner() as connection:
            connection.execute('ALTER DEFAULT PRIVILEGES IN SCHEMA nexus_pilot_refresh_v1 GRANT SELECT ON TABLES TO nexus_pilot_runtime_v1')
            defaults = connection.execute('SELECT defaclrole,defaclnamespace,defaclobjtype,defaclacl::text FROM pg_default_acl ORDER BY 1,2,3').fetchall()
        before = snapshot()
        self.assertNotEqual(execute(fixture_sql(self.source,True)).returncode,0)
        self.assertFalse(exists())
        self.assertEqual(snapshot(),before)
        with acl.owner() as connection:
            self.assertEqual(connection.execute('SELECT defaclrole,defaclnamespace,defaclobjtype,defaclacl::text FROM pg_default_acl ORDER BY 1,2,3').fetchall(),defaults)
    def test_08_bypass_runtime_aborts_without_role_mutation(self):
        with acl.conn() as connection:
            acl.validate(connection)
            connection.execute('ALTER ROLE nexus_pilot_runtime_v1 BYPASSRLS')
        self.assertNotEqual(execute(fixture_sql(self.source,True)).returncode,0)
        self.assertFalse(exists())
        with acl.conn() as connection:
            self.assertEqual(connection.execute('SELECT rolbypassrls FROM pg_roles WHERE rolname=%s',(acl.ROLE,)).fetchone(),(True,))
    def test_09_private_structure_then_current_acl_creates_no_approval(self):
        self.apply()
        text = (HERE/'activation/CURRENT_TARGET_ACL_RLS_REVIEW_ONLY.sql').read_text()
        text = text.replace("'nexus_whatsapp_inbox_teste'","'nexus_test'").replace("'nexus_inbox_teste'","'fixture_private_owner'").replace('AND (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid())',f"AND current_setting('server_version_num')::int={acl.FIXTURE_VERSION}").replace("AND :'approved_clinic_id'='nexus-piloto'","AND :'approved_clinic_id'='clinic'")
        index = text.rfind('ROLLBACK;')
        self.assertGreater(index,0)
        result = execute(text[:index]+'COMMIT;'+text[index+len('ROLLBACK;'):],variables=True)
        self.assertEqual(result.returncode,0,result.stderr)
        with acl.owner() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.private_approvals').fetchone(),(0,))
            self.assertEqual(connection.execute("SELECT count(*) FROM pg_class WHERE relrowsecurity AND relnamespace IN ('public'::regnamespace,'morpheus_changes_v1'::regnamespace,'nexus_pilot_refresh_v1'::regnamespace)").fetchone(),(10,))

def run():
    acl.acknowledge()
    with acl.conn() as connection:
        print('Disposable identity:',acl.validate(connection),flush=True)
    from rehearse_current_runtime_acl import replay
    receipt = json.loads((ROOT/'docs/evidence/integrated-runtime-acl-audit-20261114.json').read_text())
    with patch.object(acl,'baseline',lambda: replay(acl,receipt['relations'],{})):
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(PrivateStructureCases))
    print('PRIVATE_STRUCTURE_REHEARSAL_RESULT '+json.dumps({'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'skips':len(result.skipped),'proposal_sha256':hashlib.sha256(PROPOSAL.read_bytes()).hexdigest(),'connected_database_changed':False,'real_approval_created':False}),flush=True)
    return 0 if result.wasSuccessful() else 1
