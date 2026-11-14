"""Real PostgreSQL 18.7 renewal cases, synthetic identities and credentials."""
from dataclasses import asdict
from datetime import timedelta
import json
import unittest
from unittest.mock import patch
from psycopg import sql
import rehearse_test_config_activation as activation
import renew_test_config_authority as renewal
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_operator_session import AuthenticatedOperatorSession
from nexus_adaptacao.google_operator_login_pg import _json as session_json

acl=activation.acl
security=activation.security


class ConfigRenewal(activation.ConfigActivation):
    # Inherited activation tests also prove default auditing stays unchanged.
    def expired(self,session_hours=24):
        with acl.owner() as con:
            record=self.activate(con)
            now=con.execute('SELECT clock_timestamp()').fetchone()[0]
            old=now-timedelta(minutes=1)
            con.execute('UPDATE nexus_service_config_admin_v1.grants SET valid_from=%s,valid_until=%s',(old-timedelta(minutes=30),old))
            con.execute(sql.SQL('ALTER ROLE {} VALID UNTIL {}').format(sql.Identifier(security.ROLE),sql.Literal(old.isoformat())))
            expires=now+timedelta(hours=session_hours)
            context=OperatorContext('s'*43,self.fields['operator_id'],self.fields['clinic_id'],self.fields['calendar_id'],self.fields['google_account'],'c'*43,expires)
            session=AuthenticatedOperatorSession(context,now,False,True)
            self.digest=b'd'*32
            envelope=self.fixture.cipher.seal('operator-session',self.digest,session_json(asdict(session)))
            acl.insert(con,'nexus_operator_v1.sessions',dict(session_hash=self.digest,subject_hash=self.subject,expires_at=expires,revoked=False,**dict(zip(('key_id','nonce','ciphertext'),envelope))))
        return record,expires

    def renew(self,con):
        return renewal.renew(con.cursor(),cipher=self.fixture.cipher,index=self.fixture.index,fields=self.fields,owner=acl.OWNER)

    def test_09_expired_authority_renews_capped_to_session_and_same_password(self):
        original,expires=self.expired()
        before=activation.structure.ConfigApproverStructure.meta(self)
        with acl.owner() as con:record=self.renew(con)
        self.assertEqual(record['expiry'],expires)
        self.assertLessEqual((record['expiry']-record['starts']).total_seconds(),86400)
        self.assertGreater(record['revision'],original['revision'])
        self.assertEqual(record['payload'],original['payload'])
        with acl.owner() as con:
            security.verify_grant(con.cursor(),cipher=self.fixture.cipher,record=record,owner=acl.OWNER,head_timestamp_update=True)
        self.assertEqual(activation.structure.ConfigApproverStructure.meta(self),before)
        with acl.conn() as con:
            self.assertEqual(con.execute('SELECT rolpassword FROM pg_authid WHERE rolname=%s',(security.ROLE,)).fetchone()[0][:14],'SCRAM-SHA-256$')
        with activation.private.psycopg.connect(acl.DSN,user=security.ROLE,password=self.password,require_auth='scram-sha-256') as con:
            self.assertEqual(con.execute('SELECT current_user').fetchone(),(security.ROLE,))
        with self.assertRaises(PermissionError),acl.owner() as con:self.renew(con)

    def test_10_revoked_paused_inactive_and_revoked_session_refused(self):
        self.expired()
        statements=['UPDATE nexus_service_config_admin_v1.grants SET revoked=true',
            'UPDATE nexus_service_config_admin_v1.grants SET paused=true',
            'UPDATE nexus_operator_v1.principals SET active=false',
            'UPDATE nexus_operator_v1.sessions SET revoked=true']
        for statement in statements:
            with self.subTest(statement=statement),self.assertRaises(PermissionError),acl.owner() as con:
                con.execute(statement);self.renew(con)

    def test_11_acl_drift_and_role_expiry_drift_refused(self):
        self.expired()
        for statement in ['GRANT UPDATE ON nexus_approved_service_config_v1.heads TO '+security.ROLE,
                          'ALTER ROLE '+security.ROLE+' VALID UNTIL \'2099-01-01\'']:
            with self.subTest(statement=statement),self.assertRaises(PermissionError),acl.owner() as con:
                con.execute(statement);self.renew(con)

    def test_12_renewal_rollback_restores_expired_authority_and_metadata_acl(self):
        self.expired()
        with acl.owner() as con:
            old=con.execute('SELECT revision,valid_until FROM nexus_service_config_admin_v1.grants').fetchone()
            self.renew(con);con.rollback()
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT revision,valid_until FROM nexus_service_config_admin_v1.grants').fetchone(),old)
            self.assertEqual(con.execute("SELECT has_column_privilege(%s,'nexus_approved_service_config_v1.heads','updated_at','UPDATE')",(security.ROLE,)).fetchone(),(False,))

    def test_13_short_session_refused(self):
        self.expired(session_hours=0.01)
        with self.assertRaises(PermissionError),acl.owner() as con:self.renew(con)

    def test_14_metadata_acl_supports_revision_cas_but_not_revocation(self):
        self.expired()
        with acl.owner() as con:
            record=self.renew(con)
            now=record['starts'];expiry=record['expiry']
            first=con.execute("SELECT nextval('nexus_approved_service_config_v1.revision_seq')").fetchone()[0]
            base=dict(binding_hash=b'b'*32,source_ref='fixture-config',config_digest=b'c'*32,valid_from=now,valid_until=expiry,approved_at=now,key_id='fixture',nonce=b'n'*12,ciphertext=b'fixture')
            acl.insert(con,'nexus_approved_service_config_v1.revisions',dict(base,revision=first))
            acl.insert(con,'nexus_approved_service_config_v1.heads',dict(binding_hash=b'b'*32,source_ref='fixture-config',revision=first,updated_at=now))
        with activation.private.psycopg.connect(acl.DSN,user=security.ROLE,password=self.password,require_auth='scram-sha-256') as con:
            second=con.execute("SELECT nextval('nexus_approved_service_config_v1.revision_seq')").fetchone()[0]
            acl.insert(con,'nexus_approved_service_config_v1.revisions',dict(base,revision=second,supersedes_revision=first))
            self.assertEqual(con.execute('UPDATE nexus_approved_service_config_v1.heads SET revision=%s,updated_at=%s WHERE binding_hash=%s AND source_ref=%s AND revision=%s AND revoked_at IS NULL AND revocation_ref IS NULL',(second,now,b'b'*32,'fixture-config',first)).rowcount,1)
            self.assertEqual(con.execute('UPDATE nexus_approved_service_config_v1.heads SET revision=%s,updated_at=%s WHERE binding_hash=%s AND revision=%s',(second,now,b'b'*32,first)).rowcount,0)
        with self.assertRaises(activation.private.psycopg.errors.InsufficientPrivilege),activation.private.psycopg.connect(acl.DSN,user=security.ROLE,password=self.password) as con:
            con.execute('UPDATE nexus_approved_service_config_v1.heads SET revoked_at=clock_timestamp(),revocation_ref=\'x\'')
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_approved_service_config_v1.revisions').fetchone(),(2,))


def run():
    acl.acknowledge()
    receipt=json.loads((activation.private.ROOT/'docs/evidence/integrated-runtime-acl-audit-20261114.json').read_text())
    with patch.object(acl,'baseline',lambda:activation.structure.replay(acl,receipt['relations'],{})):
        result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ConfigRenewal))
    print('CONFIG_RENEWAL_FIXTURE_RESULT '+json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),connected_execution=False)),flush=True)
    return 0 if result.wasSuccessful() else 1
