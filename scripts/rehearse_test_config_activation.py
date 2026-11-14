"""Native PG18 activation and adversarial post-COMMIT checks; fixtures only."""
import importlib.util
import base64
import json
import unittest
from unittest.mock import patch
import rehearse_config_approver_structure as structure
import test_config_approver_security as security

private=structure.private
acl=private.acl
spec=importlib.util.spec_from_file_location('config_activation_crypto_fixtures',private.ROOT/'tests/test_next_pilot_scope_plan.py')
crypto=importlib.util.module_from_spec(spec);spec.loader.exec_module(crypto)


class ConfigActivation(unittest.TestCase):
    def setUp(self):
        structure.ConfigApproverStructure.setUp(self)
        self.assertEqual(structure.ConfigApproverStructure.execute(self).returncode,0)
        self.fixture=crypto.ScopePlanTests();self.fixture.setUp()
        self.fields=self.fixture.fields;self.fields['clinic_id']=acl.CLINIC
        self.password=base64.b64encode(bytes(range(224,256))).decode()
        store=security.scope.PostgresOperatorLoginStore(security.scope.forbidden_connect,self.fixture.cipher,index_key=self.fixture.index)
        self.subject=store._index('subject',['https://accounts.google.com',self.fields['google_account']])
        principal=dict(issuer='https://accounts.google.com',subject=self.fields['google_account'],
            operator_id=self.fields['operator_id'],clinic_id=acl.CLINIC,calendar_id=self.fields['calendar_id'],google_link_authorized=True)
        with acl.owner() as con:
            acl.insert(con,'nexus_operator_v1.principals',dict(subject_hash=self.subject,
                clinic_hash=store._index('clinic',[acl.CLINIC]),active=True,
                **dict(zip(('key_id','nonce','ciphertext'),self.fixture.seal('operator-principal',self.subject,principal)))))

    def activate(self,con):
        return security.activate(con.cursor(),cipher=self.fixture.cipher,index=self.fixture.index,
            fields=self.fields,password=self.password,owner=acl.OWNER)

    def verify(self,con,record):
        return security.verify_grant(con.cursor(),cipher=self.fixture.cipher,record=record,owner=acl.OWNER)

    def test_01_inert_structure_passes_strict_acl_verification(self):
        with acl.owner() as con:
            self.assertTrue(security.strict_audit(con.cursor(),owner=acl.OWNER))

    def test_02_adversarial_inert_grants_and_memberships_refused(self):
        mutations=[
            'GRANT EXECUTE ON FUNCTION '+security.FUNCTION+' TO PUBLIC',
            'GRANT EXECUTE ON FUNCTION '+security.FUNCTION+' TO '+security.ROLE+' WITH GRANT OPTION',
            'GRANT USAGE ON SCHEMA nexus_service_config_admin_v1 TO PUBLIC',
            'GRANT UPDATE ON nexus_service_config_admin_v1.grants TO '+security.ROLE,
            'GRANT '+security.ROLE+' TO fixture_other_owner',
            'GRANT SELECT ON public.nexus_family_pilot_contacts TO '+security.ROLE]
        for statement in mutations:
            with self.subTest(statement=statement),self.assertRaises(PermissionError),acl.owner() as con:
                con.execute(statement)
                security.strict_audit(con.cursor(),owner=acl.OWNER)

    def test_03_bounded_activation_and_fresh_scram_credential_work(self):
        before=structure.ConfigApproverStructure.meta(self)
        with acl.owner() as con:record=self.activate(con)
        self.assertEqual((record['expiry']-record['starts']).total_seconds(),1800)
        with acl.owner() as con:
            con.execute('SET TRANSACTION READ ONLY');self.verify(con,record)
        self.assertEqual(structure.ConfigApproverStructure.meta(self),before)
        with private.psycopg.connect(acl.DSN,user=security.ROLE,password=self.password,require_auth='scram-sha-256') as actor:
            self.assertEqual(actor.execute('SELECT current_user').fetchone(),(security.ROLE,))
            self.assertEqual(actor.execute('SELECT count(*) FROM nexus_service_config_admin_v1.grants').fetchone(),(1,))

    def test_04_unknown_or_inactive_principal_cannot_get_authority(self):
        with acl.owner() as con:con.execute('UPDATE nexus_operator_v1.principals SET active=false')
        with self.assertRaises(PermissionError),acl.owner() as con:self.activate(con)
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_service_config_admin_v1.grants').fetchone(),(0,))
            self.assertTrue(security.strict_audit(con.cursor(),owner=acl.OWNER))

    def test_05_late_public_execute_after_commit_detected_without_reactivation(self):
        with patch.object(security,'activate',wraps=security.activate) as activate:
            with acl.owner() as con:record=self.activate(con)
            with acl.owner() as con:con.execute('GRANT EXECUTE ON FUNCTION '+security.FUNCTION+' TO PUBLIC')
            with self.assertRaisesRegex(PermissionError,'function EXECUTE'),acl.owner() as con:self.verify(con,record)
        self.assertEqual(activate.call_count,1)

    def test_06_existing_activation_and_grant_never_overwritten(self):
        with acl.owner() as con:record=self.activate(con)
        with self.assertRaises(PermissionError),acl.owner() as con:self.activate(con)
        with acl.owner() as con:self.verify(con,record)

    def test_07_expired_grant_denied_without_renewal(self):
        with acl.owner() as con:record=self.activate(con)
        with acl.owner() as con:con.execute("UPDATE nexus_service_config_admin_v1.grants SET valid_from=clock_timestamp()-interval '2 minutes',valid_until=clock_timestamp()-interval '1 second'")
        with self.assertRaises(PermissionError),acl.owner() as con:self.verify(con,record)

    def test_08_function_body_drift_refused(self):
        with acl.owner() as con:
            con.execute('CREATE OR REPLACE FUNCTION '+security.FUNCTION.replace('(bytea)','(expected_binding bytea)')+''' RETURNS TABLE(revision bigint,valid_from timestamptz,valid_until timestamptz,permission_enabled boolean,paused boolean,revoked boolean,key_id text,nonce bytea,ciphertext bytea) LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$SELECT revision,valid_from,valid_until,permission_enabled,paused,revoked,key_id,nonce,ciphertext FROM nexus_service_config_admin_v1.grants$$''')
        with self.assertRaisesRegex(PermissionError,'function changed'),acl.owner() as con:
            security.strict_audit(con.cursor(),owner=acl.OWNER)


def run():
    acl.acknowledge()
    receipt=json.loads((private.ROOT/'docs/evidence/integrated-runtime-acl-audit-20261114.json').read_text())
    with patch.object(acl,'baseline',lambda:structure.replay(acl,receipt['relations'],{})):
        result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ConfigActivation))
    print('CONFIG_ACTIVATION_FIXTURE_RESULT '+json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),skips=len(result.skipped),connected_execution=False)),flush=True)
    return 0 if result.wasSuccessful() else 1
