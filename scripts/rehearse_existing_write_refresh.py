"""Native PG18 pre-run refresh custody, fake OAuth only."""
import json,unittest
from datetime import timedelta
import rehearse_test_write_scope_integrated as integrated
from refresh_existing_test_write import ExistingTestWriteRefresh,CLIENT,TABLE
from nexus_adaptacao.google_oauth_pg_storage import SCHEMA_SQL as READ_SCHEMA,_binding
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding

acl=integrated.acl


class Refresh(unittest.TestCase):
    def setUp(self):
        case=integrated.Integrated();case.setUp();self.case=case
        with acl.owner() as con:
            con.execute('DROP SCHEMA IF EXISTS nexus_private_test_write_refresh_v1 CASCADE')
            case.stage(con)
            con.execute('DROP SCHEMA IF EXISTS nexus_oauth_v1 CASCADE');con.execute(READ_SCHEMA)
            self.now=con.execute('SELECT clock_timestamp()').fetchone()[0]
            from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
            vault=PostgresWriteCredentialVault(lambda:None,case.cipher,index_key=case.index,clock=lambda:self.now)
            binding=vault._binding_fields(case.fields)
            row=con.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s',(binding,)).fetchone()
            old,ref,_=vault._decode_fields(case.fields,row)
            old.update(oauth_client_id=CLIENT,expires_at=(self.now-timedelta(minutes=10)).isoformat())
            envelope=case.cipher.seal('google-write-credential-v1',binding+ref,json.dumps(old).encode())
            con.execute('UPDATE nexus_google_write_oauth_v1.credentials SET key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s',(*envelope,binding))
            self.rh=_binding(VerifiedAccountBinding(case.fields['clinic_id'],case.fields['calendar_id'],case.fields['google_account']),case.index)
            self.read=dict(clinic_id=case.fields['clinic_id'],calendar_id=case.fields['calendar_id'],google_account=case.fields['google_account'],access_token='A'*40,refresh_token='Q'*40,expires_at=(self.now+timedelta(hours=1)).isoformat(),granted_scopes=['https://www.googleapis.com/auth/calendar.events.readonly','openid'])
            con.execute('INSERT INTO nexus_oauth_v1.tokens VALUES(%s,%s,%s,%s)',(self.rh,*case.cipher.seal('tokens',self.rh,json.dumps(self.read).encode())))
        self.calls=[]
    def job(self):return ExistingTestWriteRefresh(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,owner=acl.OWNER)
    def provider(self,old,secret):
        self.calls.append(1)
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_google_write_oauth_v1.credential_locks').fetchone(),(1,))
        return dict(access_token='N'*40,expires_in=3600,token_type='Bearer')
    def test_refresh_preserves_current_authority_and_retains_private_receipt(self):
        before=self.case.state();job=self.job();result=job.execute('fixture-client-secret',transport=self.provider)
        self.assertEqual(result['status'],'EXISTING_TEST_WRITE_REFRESHED_VERIFIED',result)
        self.assertTrue(result['provider_called']);self.assertEqual(self.calls,[1]);self.assertEqual(self.case.state(),before)
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT state,response_key IS NOT NULL FROM '+TABLE).fetchone(),('complete',True))
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_google_write_oauth_v1.credential_locks').fetchone(),(0,))
        with self.assertRaises(PermissionError):job.execute('fixture-client-secret',transport=self.provider)
        result=self.job().execute('fixture-client-secret',transport=self.provider)
        self.assertEqual(result['status'],'REFUSED_BEFORE_CLAIM');self.assertEqual(self.calls,[1])
    def test_provider_failure_keeps_owned_lock_without_repeat(self):
        def fail(*args):self.calls.append(1);raise TimeoutError()
        result=self.job().execute('fixture-client-secret',transport=fail)
        self.assertEqual(result['status'],'STATE_UNCONFIRMED_DO_NOT_RETRY');self.assertEqual(self.calls,[1])
        with acl.owner() as con:self.assertEqual(con.execute('SELECT count(*) FROM nexus_google_write_oauth_v1.credential_locks').fetchone(),(1,))
    def test_invalid_response_retained_without_credential_replacement(self):
        def invalid(*args):self.calls.append(1);return dict(access_token='N'*40,expires_in=3600,token_type='Bearer',scope='https://www.googleapis.com/auth/drive')
        result=self.job().execute('fixture-client-secret',transport=invalid)
        self.assertEqual(result['status'],'STATE_UNCONFIRMED_DO_NOT_RETRY')
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT state,response_key IS NOT NULL FROM '+TABLE).fetchone(),('response_retained',True))
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_google_write_oauth_v1.credential_locks').fetchone(),(1,))
    def test_shared_refresh_token_refused_before_claim(self):
        self.read['refresh_token']='R'*40
        with acl.owner() as con:con.execute('UPDATE nexus_oauth_v1.tokens SET key_id=%s,nonce=%s,ciphertext=%s',self.case.cipher.seal('tokens',self.rh,json.dumps(self.read).encode()))
        result=self.job().execute('fixture-client-secret',transport=self.provider)
        self.assertEqual(result['status'],'REFUSED_BEFORE_CLAIM');self.assertEqual(self.calls,[])
    def test_revocation_refuses_before_claim(self):
        with acl.owner() as con:con.execute('UPDATE nexus_google_write_policy_v1.policies SET revoked=true')
        result=self.job().execute('fixture-client-secret',transport=self.provider)
        self.assertEqual(result['status'],'REFUSED_BEFORE_CLAIM');self.assertEqual(self.calls,[])
    def test_active_run_refuses_before_claim(self):
        acl.scope_seed()
        result=self.job().execute('fixture-client-secret',transport=self.provider)
        self.assertEqual(result['status'],'REFUSED_BEFORE_CLAIM');self.assertEqual(self.calls,[])
    def test_policy_row_is_locked_through_provider_exchange(self):
        def exchange(old,secret):
            with self.assertRaises(integrated.base.private.psycopg.errors.LockNotAvailable),acl.owner() as contender:
                contender.execute('SELECT * FROM nexus_google_write_policy_v1.policies FOR UPDATE NOWAIT')
            return self.provider(old,secret)
        result=self.job().execute('fixture-client-secret',transport=exchange)
        self.assertEqual(result['status'],'EXISTING_TEST_WRITE_REFRESHED_VERIFIED',result)
    def test_postcommit_readback_failure_never_repeats_provider(self):
        job=self.job()
        def fail(cur):raise PermissionError('synthetic late readback failure')
        job._snapshot_readonly=fail
        result=job.execute('fixture-client-secret',transport=self.provider)
        self.assertEqual(result['status'],'STATE_UNCONFIRMED_DO_NOT_RETRY');self.assertEqual(self.calls,[1])
        with self.assertRaises(PermissionError):job.execute('fixture-client-secret',transport=self.provider)


def run():
    r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Refresh))
    print('CURRENT_TEST_WRITE_REFRESH_FIXTURE '+json.dumps(dict(tests=r.testsRun,failures=len(r.failures),errors=len(r.errors),provider_called=False,connected_execution=False)))
    return 0 if r.wasSuccessful() else 1
