"""Disposable PG18 coordinator with authentic synthetic encrypted snapshots."""
import json,unittest,hashlib
from datetime import timedelta
from unittest.mock import patch
import rehearse_test_write_scope as base
import run_test_write_scope_once as coordinator
import load_test_write_scope_inputs as loader
from nexus_adaptacao.google_operator_login_pg import SCHEMA_SQL as OPERATOR
from nexus_adaptacao.google_oauth_write_vault_pg import SCHEMA_SQL as VAULT,PostgresWriteCredentialVault
from nexus_adaptacao.google_approved_service_config_pg import _content_data,_instant,_canonical
from nexus_adaptacao.google_oauth_pg_storage import _json
acl=base.acl

class Integrated(base.NativeRenewal):
    def setUp(self):
        super().setUp()
        f=base.crypto.ScopePlanTests();f.setUp()
        f.fields={k:self.args['fields'][k] for k in ('operator_id','clinic_id','calendar_id','google_account')}
        f.now=self.args['now'];rows=f.rows();self.fields=f.fields
        self.cipher,self.index=f.cipher,f.index
        store=base.PostgresOperatorLoginStore(lambda:None,self.cipher,index_key=self.index)
        subject=store._index('subject',['https://accounts.google.com',f.fields['google_account']])
        session_hash=b's'*32;expiry=self.args['session_expires_at'];a=self.args['approved']
        session=dict(context=dict(session_id='S'*43,operator_id=f.fields['operator_id'],clinic_id=f.fields['clinic_id'],calendar_id=f.fields['calendar_id'],expected_google_account=f.fields['google_account'],csrf_token='C'*43,expires_at=expiry.isoformat()),authenticated_at=f.now.isoformat(),revoked=False,google_link_authorized=True)
        binding=dict(clinic_id=a.clinic_id,calendar_id=a.calendar_id,service_id='consulta-piloto',professional_id='profissional-piloto',unit_id='unidade-piloto')
        payload=dict(schema_version=2 if a.content.scheduling_rules is not None else 1,source_ref=a.source_ref,revision=a.revision,**binding,content=_content_data(a.content),approval_event_ref=a.approval_event_ref,approver_ref=a.approver_ref,approver_subject=a.approver_subject,administrative_grant_ref=a.administrative_grant_ref,administrative_grant_revision=a.administrative_grant_revision,approved_at=_instant(a.approved_at),supersedes_revision=None)
        canonical=_canonical(payload).encode();digest=hashlib.sha256(canonical).digest()
        with acl.owner() as con:
            for schema in ('nexus_operator_v1','nexus_google_write_oauth_v1','nexus_approved_service_config_v1'):
                con.execute('DROP SCHEMA IF EXISTS '+schema+' CASCADE')
            con.execute(OPERATOR);con.execute('CREATE SCHEMA nexus_google_write_oauth_v1');con.execute(VAULT)
            con.execute((base.private.ROOT/'nexus_integrado/sql/google_approved_service_config_v1.sql').read_text())
            con.execute('INSERT INTO nexus_operator_v1.principals VALUES(%s,%s,%s,%s,%s,%s)',(subject,*rows[0]))
            con.execute('INSERT INTO nexus_operator_v1.sessions VALUES(%s,%s,%s,false,%s,%s,%s)',(session_hash,subject,expiry,*f.seal('operator-session',session_hash,session)))
            vault=PostgresWriteCredentialVault(lambda:None,self.cipher,index_key=self.index,clock=lambda:f.now)
            con.execute('INSERT INTO nexus_google_write_oauth_v1.credentials VALUES(%s,%s,%s,%s,%s,%s)',(vault._binding_fields(f.fields),*rows[3]))
            policy=self.args['policy'];scope=self.args['fields']
            envelope=f.seal('google-write-policy-v1',self.ph,dict(scope,policy_ref=policy.policy_ref,consent_ref=policy.consent_ref,credential_ref=bytes(rows[3][0]).hex()))
            con.execute('UPDATE nexus_google_write_policy_v1.policies SET key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s',(*envelope,self.ph))
            con.execute('INSERT INTO nexus_approved_service_config_v1.revisions VALUES(%s,%s,%s,%s,%s,%s,%s,NULL,%s,%s,%s)',(self.ch,a.revision,a.source_ref,digest,a.content.effective_from,a.content.valid_until,a.approved_at,*self.cipher.seal('approved-service-config-v1',self.ch,canonical)))
            con.execute('INSERT INTO nexus_approved_service_config_v1.heads VALUES(%s,%s,%s,%s,NULL,NULL)',(self.ch,a.source_ref,a.revision,f.now))
        with acl.owner() as con:self.args=loader.authenticated_inputs(con.cursor(),cipher=self.cipher,index=self.index,fields=self.fields)
    def test_autocommit_refused_without_mutation(self):
        before=self.state()
        with acl.owner() as con:
            con.autocommit=True
            r=coordinator.execute_once(con,cipher=self.cipher,index=self.index,fields=self.fields)
        self.assertEqual(r['status'],'REFUSED_BEFORE_COMMIT');self.assertEqual(self.state(),before)
    def test_coordinator_concurrent_lock_refused(self):
        before=self.state()
        with acl.owner() as first:
            first.execute('LOCK TABLE nexus_operator_pilot_scope_v1.scopes IN SHARE ROW EXCLUSIVE MODE')
            with acl.owner() as second:r=coordinator.execute_once(second,cipher=self.cipher,index=self.index,fields=self.fields)
        self.assertEqual(r['status'],'REFUSED_BEFORE_COMMIT');self.assertEqual(self.state(),before)
    def test_integrated_commit_and_real_postcommit_decode(self):
        with acl.owner() as con:
            result=coordinator.execute_once(con,cipher=self.cipher,index=self.index,fields=self.fields)
        self.assertEqual(result['status'],'WRITE_SCOPE_RENEWED_POSTCOMMIT_VERIFIED',result)
    def test_revoked_real_session_refused_before_commit(self):
        with acl.owner() as con:con.execute('UPDATE nexus_operator_v1.sessions SET revoked=true')
        before=self.state()
        with acl.owner() as con:r=coordinator.execute_once(con,cipher=self.cipher,index=self.index,fields=self.fields)
        self.assertEqual(r['status'],'REFUSED_BEFORE_COMMIT');self.assertEqual(self.state(),before)
    def test_postcommit_check_failure_is_uncertain_not_retried(self):
        original=coordinator.verify_result;calls=[]
        def check(*args,**kwargs):
            calls.append(1)
            if len(calls)==2:raise RuntimeError('fixture late failure')
            return original(*args,**kwargs)
        with patch.object(coordinator,'verify_result',check),acl.owner() as con:r=coordinator.execute_once(con,cipher=self.cipher,index=self.index,fields=self.fields)
        self.assertEqual(r['status'],'STATE_UNCONFIRMED_DO_NOT_RETRY');self.assertEqual(len(calls),2)
    # Base contract cases use the refreshed inputs and real schema too.
    def test_commit_advances_real_triggers_and_inserts_scope(self):
        with acl.owner() as con:r=self.stage(con)
        self.assertGreater(r['policy_revision'],self.args['policy'].revision)
        self.assertEqual(self.state()[1],(1,))

def run():
    r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Integrated))
    print('INTEGRATED_WRITE_SCOPE_RESULT '+json.dumps(dict(tests=r.testsRun,failures=len(r.failures),errors=len(r.errors),connected_execution=False)))
    return 0 if r.wasSuccessful() else 1

