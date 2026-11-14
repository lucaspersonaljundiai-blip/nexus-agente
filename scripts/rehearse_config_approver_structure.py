"""Fictitious PG18 verification of the inert current-test approver structure."""
import json
import unittest
from unittest.mock import patch
import rehearse_private_approval_structure as private
from rehearse_current_runtime_acl import replay
import apply_real_test_runtime_acl as acl_apply
from nexus_adaptacao.google_operator_login_pg import SCHEMA_SQL as OPERATOR_SCHEMA

acl=private.acl
SOURCE=private.HERE/'activation/CURRENT_TARGET_CONFIG_APPROVER_STRUCTURE_REVIEW_ONLY.sql'
ROLE='nexus_pilot_config_approver_v1'


class ConfigApproverStructure(unittest.TestCase):
    def setUp(self):
        if acl.FIXTURE_VERSION!=180007:raise PermissionError('PG18.7 fixture only')
        with acl.conn() as con:
            for name in ('nexus_operator_v1','nexus_service_config_admin_v1','nexus_approved_service_config_v1'):
                con.execute('DROP SCHEMA IF EXISTS '+name+' CASCADE')
            if con.execute('SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname=%s)',(ROLE,)).fetchone()[0]:
                con.execute('DROP OWNED BY '+ROLE)
                con.execute('DROP ROLE '+ROLE)
        acl.reset()
        with acl.conn() as con:con.execute('ALTER ROLE fixture_private_owner CREATEROLE')
        with acl.owner() as con:
            con.execute(OPERATOR_SCHEMA)
            con.execute((private.ROOT/'nexus_integrado/sql/google_approved_service_config_v1.sql').read_text())
        self.source=SOURCE.read_text()
        for old,new in {"'nexus_whatsapp_inbox_teste'":"'nexus_test'",'DATABASE nexus_whatsapp_inbox_teste':'DATABASE nexus_test',
            "'nexus_inbox_teste'":"'fixture_private_owner'",'NOT COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false)':'false'}.items():
            self.assertIn(old,self.source);self.source=self.source.replace(old,new)
        self.relations=acl_apply.targets((acl_apply.scope.ROOT/acl_apply.scope.ACL_PATH).read_text())

    def meta(self):
        with acl.owner() as con:return acl_apply.metadata(con.cursor(),self.relations)

    def present(self):
        with acl.conn() as con:return con.execute("SELECT to_regnamespace('nexus_service_config_admin_v1') IS NOT NULL, to_regrole(%s) IS NOT NULL",(ROLE,)).fetchone()

    def execute(self,source=None,commit=True):
        source=source or self.source
        self.assertTrue(source.rstrip().endswith('ROLLBACK;'))
        if commit:source=source.rstrip()[:-len('ROLLBACK;')]+'COMMIT;'
        return private.execute(source)

    def test_01_commit_is_inert_and_does_not_change_runtime_acl(self):
        before=self.meta();result=self.execute()
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.present(),(True,True))
        self.assertEqual(self.meta(),before)
        with acl.conn() as con:
            self.assertEqual(con.execute('SELECT rolcanlogin,rolinherit,rolsuper,rolbypassrls,rolcreaterole,rolcreatedb FROM pg_roles WHERE rolname=%s',(ROLE,)).fetchone(),(False,)*6)
            self.assertEqual(con.execute('SELECT pg_has_role(%s,%s,\'MEMBER\')',(acl.ROLE,ROLE)).fetchone(),(False,))

    def test_02_default_rollback_preserves_absence(self):
        before=self.meta();result=self.execute(commit=False)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.present(),(False,False))
        self.assertEqual(self.meta(),before)

    def test_03_preexisting_namespace_never_replaced(self):
        with acl.owner() as con:con.execute('CREATE SCHEMA nexus_service_config_admin_v1')
        self.assertNotEqual(self.execute().returncode,0)
        self.assertEqual(self.present(),(True,False))

    def test_04_preexisting_role_never_replaced(self):
        with acl.conn() as con:con.execute('CREATE ROLE '+ROLE+' NOLOGIN')
        self.assertNotEqual(self.execute().returncode,0)
        self.assertEqual(self.present(),(False,True))

    def test_05_late_public_grant_rolls_back_entire_structure(self):
        source=self.source.replace('DO $post$',
            'GRANT SELECT ON nexus_service_config_admin_v1.grants TO PUBLIC;\nDO $post$')
        self.assertNotEqual(self.execute(source).returncode,0)
        self.assertEqual(self.present(),(False,False))

    def test_06_dedicated_role_reads_but_cannot_issue_authority_and_runtime_cannot_use_lock(self):
        self.assertEqual(self.execute().returncode,0)
        with acl.conn() as con:
            con.execute('SET ROLE '+ROLE)
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_service_config_admin_v1.grants').fetchone(),(0,))
            self.assertEqual(con.execute('SELECT * FROM nexus_service_config_admin_v1.lock_grant_for_approval(%s)',(b'x'*32,)).fetchall(),[])
        from psycopg.errors import InsufficientPrivilege
        with self.assertRaises(InsufficientPrivilege),acl.conn() as con:
            con.execute('SET ROLE '+ROLE)
            con.execute('UPDATE nexus_service_config_admin_v1.grants SET permission_enabled=true')
        with self.assertRaises(InsufficientPrivilege),acl.runtime() as con:
            con.execute('SELECT * FROM nexus_service_config_admin_v1.lock_grant_for_approval(%s)',(b'x'*32,))


def run():
    acl.acknowledge()
    receipt=json.loads((private.ROOT/'docs/evidence/integrated-runtime-acl-audit-20261114.json').read_text())
    with patch.object(acl,'baseline',lambda:replay(acl,receipt['relations'],{})):
        result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ConfigApproverStructure))
    print('CONFIG_APPROVER_STRUCTURE_FIXTURE_RESULT '+json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),skips=len(result.skipped),connected_execution=False)),flush=True)
    return 0 if result.wasSuccessful() else 1
