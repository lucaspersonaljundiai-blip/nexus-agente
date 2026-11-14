"""Native disposable PostgreSQL atomicity and locking checks; synthetic rows."""
import sys,json,unittest
from datetime import datetime,timezone,timedelta
from dataclasses import replace
import rehearse_private_approval_structure as private
sys.path.insert(0,str(private.ROOT/'tests'))
import test_test_write_scope_renewal_plan as fixtures
import test_next_pilot_scope_plan as crypto
from write_test_scope_transaction import stage_renewal
from nexus_adaptacao.google_write_policy_pg import SCHEMA_SQL
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_oauth_pg_storage import _digest,_json
acl=private.acl

class NativeRenewal(unittest.TestCase):
    def setUp(self):
        self.assertEqual(acl.FIXTURE_VERSION,180007)
        acl.reset()
        f=fixtures.RenewalPlan();f.setUp();self.args=f.args
        now=datetime.now(timezone.utc)
        self.args.update(now=now,session_expires_at=now+timedelta(hours=3))
        self.args['policy']=replace(self.args['policy'],valid_until=now-timedelta(minutes=1))
        a=self.args['approved'];self.args['approved']=replace(a,approved_at=now-timedelta(minutes=1),content=replace(a.content,effective_from=now-timedelta(minutes=1),valid_until=now+timedelta(hours=3)))
        c=crypto.ScopePlanTests();c.setUp();self.cipher,self.index=c.cipher,c.index
        store=PostgresOperatorLoginStore(lambda:None,self.cipher,index_key=self.index)
        f=self.args['fields'];self.ph=_digest(self.index,'google-write-policy-binding-v1',list(f.values()))
        self.ch=store._index('approved-service-config-v1',[f['clinic_id'],f['calendar_id'],'consulta-piloto',f['professional_id'],f['unit_id']])
        p=self.args['policy'];envelope=self.cipher.seal('google-write-policy-v1',self.ph,_json(dict(f,policy_ref=p.policy_ref,consent_ref=p.consent_ref,credential_ref=p.credential_ref)))
        with acl.owner() as con:
            for schema in ('nexus_google_write_policy_v1','nexus_operator_pilot_scope_v1','nexus_approved_service_config_v1'):
                con.execute('DROP SCHEMA IF EXISTS '+schema+' CASCADE')
            con.execute(SCHEMA_SQL)
            con.execute('ALTER TABLE nexus_google_write_policy_v1.policies ADD COLUMN cancel_authorized boolean NOT NULL DEFAULT false, ADD COLUMN reschedule_authorized boolean NOT NULL DEFAULT false')
            con.execute((private.ROOT/'nexus_integrado/sql/operator_pilot_scope_v1.sql').read_text())
            con.execute('CREATE SCHEMA nexus_approved_service_config_v1; CREATE TABLE nexus_approved_service_config_v1.heads(binding_hash bytea PRIMARY KEY,source_ref text,revision bigint,revoked_at timestamptz,revocation_ref text)')
            # Trigger generates 1 on first insert; match authenticated synthetic snapshot.
            con.execute('INSERT INTO nexus_google_write_policy_v1.policies(binding_hash,revision,valid_until,write_enrollment_authorized,clinic_write_consented,paused,revoked,key_id,nonce,ciphertext) VALUES(%s,1,%s,true,true,false,false,%s,%s,%s)',(self.ph,p.valid_until,*envelope))
            con.execute('INSERT INTO nexus_approved_service_config_v1.heads VALUES(%s,%s,%s,NULL,NULL)',(self.ch,a.source_ref,a.revision))
        self.args['policy']=replace(p,revision=1)
    def stage(self,con):return stage_renewal(con.cursor(),cipher=self.cipher,index=self.index,**self.args)
    def state(self):
        with acl.owner() as con:return con.execute('SELECT revision,create_authorized,refresh_authorized,cancel_authorized,reschedule_authorized FROM nexus_google_write_policy_v1.policies').fetchall(),con.execute('SELECT count(*) FROM nexus_operator_pilot_scope_v1.scopes').fetchone()
    def test_commit_advances_real_triggers_and_inserts_scope(self):
        with acl.owner() as con:r=self.stage(con)
        self.assertGreater(r['policy_revision'],1)
        self.assertEqual(self.state(),([(2,True,True,True,True)],(1,)))
    def test_exception_after_both_writes_rolls_back_all(self):
        before=self.state()
        with self.assertRaises(RuntimeError),acl.owner() as con:
            self.stage(con);raise RuntimeError('fixture rollback')
        self.assertEqual(self.state(),before)
    def test_concurrent_scope_lock_refuses_without_mutation(self):
        before=self.state()
        with acl.owner() as first:
            first.execute('LOCK TABLE nexus_operator_pilot_scope_v1.scopes IN SHARE ROW EXCLUSIVE MODE')
            with self.assertRaises(private.psycopg.errors.LockNotAvailable),acl.owner() as second:self.stage(second)
        self.assertEqual(self.state(),before)
    def test_changed_revision_refuses_without_scope(self):
        with acl.owner() as con:con.execute('UPDATE nexus_google_write_policy_v1.policies SET paused=true')
        before=self.state()
        with self.assertRaises(PermissionError),acl.owner() as con:self.stage(con)
        self.assertEqual(self.state(),before)
    def test_second_activation_not_repeated(self):
        with acl.owner() as con:self.stage(con)
        before=self.state()
        with self.assertRaises(PermissionError),acl.owner() as con:self.stage(con)
        self.assertEqual(self.state(),before)

def run():
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(NativeRenewal))
    print('NATIVE_WRITE_SCOPE_RESULT '+json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),connected_execution=False)))
    return 0 if result.wasSuccessful() else 1
