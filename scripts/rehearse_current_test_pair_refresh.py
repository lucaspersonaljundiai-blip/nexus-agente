"""Real local PG18 pre-run pair refresh; fake provider only."""
from datetime import timedelta
from unittest.mock import patch
import json,unittest
import rehearse_current_test_finite_custody as finite
from current_test_pair_refresh import CurrentTestPairRefresh,TABLE

acl=finite.acl


class Pair(unittest.TestCase):
    def setUp(self):
        fixture=finite.Custody();fixture.setUp();self.fixture=fixture;self.case=fixture.case
        with acl.owner() as con:
            con.execute('DROP SCHEMA IF EXISTS nexus_current_test_pair_refresh_v1 CASCADE')
            con.execute('DROP SCHEMA IF EXISTS nexus_current_test_pair_refresh_v2 CASCADE')
            con.execute('DROP SCHEMA IF EXISTS nexus_current_test_pair_refresh_v3 CASCADE')
            job=fixture.job();row=con.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s',(job.group,)).fetchone()
            data=job.store._open('tokens',job.group,row);data['expires_at']=(fixture.now-timedelta(minutes=5)).isoformat()
            con.execute('UPDATE nexus_oauth_v1.tokens SET key_id=%s,nonce=%s,ciphertext=%s',self.case.cipher.seal('tokens',job.group,json.dumps(data).encode()))
        self.calls=[]
    def job(self):return CurrentTestPairRefresh(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,target=finite.TARGET,digest_key=finite.KEY,run_id='fixture-pair-run-0001',deployment_ref='d'*40,owner=acl.OWNER)
    def provider(self,old,secret):
        lane='read' if 'https://www.googleapis.com/auth/calendar.events.readonly' in old['granted_scopes'] else 'write'
        self.calls.append(lane)
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_oauth_v1.enrollment_locks').fetchone(),(1,))
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_google_write_oauth_v1.credential_locks').fetchone(),(1,))
        return dict(access_token=('B' if lane=='read' else 'C')*40,refresh_token=('D' if lane=='read' else 'E')*40,token_type='Bearer',expires_in=3600,scope=' '.join(old['granted_scopes']))
    def test_pair_rotations_are_retained_stored_and_known_unlocked(self):
        old=self.case.state();job=self.job();result=job.execute_once('fixture-secret',transport=self.provider)
        self.assertEqual(result['status'],'CURRENT_TEST_PAIR_REFRESHED_VERIFIED',result)
        self.assertEqual(self.calls,['read','write']);self.assertEqual(self.case.state(),old)
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT lane,state,response_key IS NOT NULL FROM '+TABLE+' ORDER BY lane').fetchall(),[('read','complete',True),('write','complete',True)])
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_oauth_v1.enrollment_locks').fetchone(),(0,))
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_google_write_oauth_v1.credential_locks').fetchone(),(0,))
        custody=self.fixture.job();custody.prepare_once(opens_at=self.fixture.now+timedelta(minutes=4));custody.heartbeat()
    def test_no_same_or_new_process_repeat(self):
        job=self.job();self.assertEqual(job.execute_once('fixture',transport=self.provider)['status'],'CURRENT_TEST_PAIR_REFRESHED_VERIFIED')
        with self.assertRaises(PermissionError):job.execute_once('fixture',transport=self.provider)
        result=self.job().execute_once('fixture',transport=self.provider)
        self.assertEqual(result['status'],'REFUSED_BEFORE_CLAIM');self.assertEqual(self.calls,['read','write'])
    def test_second_provider_uncertainty_retains_both_exclusions(self):
        def provider(old,secret):
            if self.calls==['read']:self.calls.append('write');raise TimeoutError()
            return self.provider(old,secret)
        result=self.job().execute_once('fixture',transport=provider)
        self.assertEqual(result['status'],'STATE_UNCONFIRMED_DO_NOT_RETRY')
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT lane,state FROM '+TABLE+' ORDER BY lane').fetchall(),[('read','stored'),('write','claimed')])
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_oauth_v1.enrollment_locks').fetchone(),(1,))
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_google_write_oauth_v1.credential_locks').fetchone(),(1,))
    def test_foreign_scope_retained_without_token_cas(self):
        def provider(old,secret):
            response=self.provider(old,secret);response['scope']='https://www.googleapis.com/auth/drive';return response
        result=self.job().execute_once('fixture',transport=provider)
        self.assertEqual(result['status'],'STATE_UNCONFIRMED_DO_NOT_RETRY');self.assertEqual(self.calls,['read'])
        with acl.owner() as con:self.assertEqual(con.execute("SELECT state,response_key IS NOT NULL FROM "+TABLE+" WHERE lane='read'").fetchone(),('response_retained',True))
    def test_revoke_before_claim_makes_no_provider_call(self):
        with acl.owner() as con:con.execute('UPDATE nexus_google_write_policy_v1.policies SET revoked=true')
        result=self.job().execute_once('fixture',transport=self.provider)
        self.assertEqual(result['status'],'REFUSED_BEFORE_CLAIM');self.assertEqual(self.calls,[])
    def test_shared_rotated_grant_is_retained_and_held(self):
        job=self.job()
        with acl.owner() as con:
            row=con.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials').fetchone()
            old,_,_=job.vault._decode_fields(self.case.fields,row)
        def provider(read,secret):
            result=self.provider(read,secret);result['refresh_token']=old['refresh_token'];return result
        result=job.execute_once('fixture',transport=provider)
        self.assertEqual(result['status'],'STATE_UNCONFIRMED_DO_NOT_RETRY');self.assertEqual(self.calls,['read'])
    def test_policy_locked_during_both_provider_requests(self):
        def provider(old,secret):
            import psycopg
            with self.assertRaises(psycopg.errors.LockNotAvailable),acl.owner() as contender:contender.execute('SELECT * FROM nexus_calendar_policy_v1.policies FOR UPDATE NOWAIT')
            return self.provider(old,secret)
        result=self.job().execute_once('fixture',transport=provider)
        self.assertEqual(result['status'],'CURRENT_TEST_PAIR_REFRESHED_VERIFIED',result)
    def test_lost_final_readback_is_not_retried(self):
        job=self.job();original=job._rows
        def rows(cur,*,locking=True):
            if not locking:raise PermissionError('fixture lost readback')
            return original(cur,locking=locking)
        job._rows=rows
        result=job.execute_once('fixture',transport=self.provider)
        self.assertEqual(result['status'],'STATE_UNCONFIRMED_DO_NOT_RETRY');self.assertEqual(self.calls,['read','write'])
        with self.assertRaises(PermissionError):job.execute_once('fixture',transport=self.provider)
        with acl.owner() as con:self.assertEqual(con.execute('SELECT lane,state FROM '+TABLE+' ORDER BY lane').fetchall(),[('read','complete'),('write','complete')])


    def second_round_fixture(self,close=True):
        self.assertEqual(self.job().execute_once('fixture',transport=self.provider)['status'],'CURRENT_TEST_PAIR_REFRESHED_VERIFIED')
        closer,args=self.fixture.second_expired_fixture()
        if close:closer.close_expired_unused_once(**args)
        with acl.owner() as con:
            row=con.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s',(closer.group,)).fetchone()
            data=closer.store._open('tokens',closer.group,row);data['expires_at']=(self.fixture.now+timedelta(minutes=5)).isoformat()
            con.execute('UPDATE nexus_oauth_v1.tokens SET key_id=%s,nonce=%s,ciphertext=%s',self.case.cipher.seal('tokens',closer.group,json.dumps(data).encode()))
            self.first_round=con.execute('SELECT row_to_json(t)::text FROM '+TABLE+' t ORDER BY lane').fetchall()
        def job():return CurrentTestPairRefresh(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,target=finite.TARGET,digest_key=finite.KEY,run_id='fixture-second-pair-run',deployment_ref='f'*40,owner=acl.OWNER,journal_round=2,retained_runs=args['retained_runs'])
        return job

    def test_second_round_preserves_first_round_and_both_closed_claims(self):
        factory=self.second_round_fixture();job=factory();result=job.execute_once('fixture',transport=self.provider)
        self.assertEqual(result['status'],'CURRENT_TEST_PAIR_REFRESHED_VERIFIED',result)
        self.assertEqual(self.calls,['read','write','read','write'])
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT row_to_json(t)::text FROM '+TABLE+' t ORDER BY lane').fetchall(),self.first_round)
            self.assertEqual(con.execute('SELECT lane,state FROM nexus_current_test_pair_refresh_v2.attempts ORDER BY lane').fetchall(),[('read','complete'),('write','complete')])
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.private_approvals').fetchone(),(2,))
        with self.assertRaises(PermissionError):job.execute_once('fixture',transport=self.provider)
        self.assertEqual(factory().execute_once('fixture',transport=self.provider)['status'],'REFUSED_BEFORE_CLAIM')
        self.assertEqual(len(self.calls),4)

    def test_second_round_refuses_unreconciled_latest_custody(self):
        factory=self.second_round_fixture(close=False)
        self.assertEqual(factory().execute_once('fixture',transport=self.provider)['status'],'REFUSED_BEFORE_CLAIM')
        self.assertEqual(self.calls,['read','write'])

    def test_second_round_uncertain_provider_retains_new_exclusions(self):
        factory=self.second_round_fixture()
        def uncertain(old,secret):
            if 'https://www.googleapis.com/auth/calendar.events' in old['granted_scopes']:raise TimeoutError()
            return self.provider(old,secret)
        self.assertEqual(factory().execute_once('fixture',transport=uncertain)['status'],'STATE_UNCONFIRMED_DO_NOT_RETRY')
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT row_to_json(t)::text FROM '+TABLE+' t ORDER BY lane').fetchall(),self.first_round)
            self.assertEqual(con.execute('SELECT lane,state FROM nexus_current_test_pair_refresh_v2.attempts ORDER BY lane').fetchall(),[('read','stored'),('write','claimed')])
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_oauth_v1.enrollment_locks').fetchone(),(1,))
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_google_write_oauth_v1.credential_locks').fetchone(),(1,))


    def third_round_fixture(self):
        from current_test_pair_refresh import DDL
        self.assertEqual(self.job().execute_once('fixture',transport=self.provider)['status'],'CURRENT_TEST_PAIR_REFRESHED_VERIFIED')
        closer,args=self.fixture.third_expired_fixture();closer.close_expired_unused_once(**args)
        with acl.owner() as con:
            row=con.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s',(closer.group,)).fetchone()
            data=closer.store._open('tokens',closer.group,row);data['expires_at']=(self.fixture.now+timedelta(minutes=5)).isoformat()
            con.execute('UPDATE nexus_oauth_v1.tokens SET key_id=%s,nonce=%s,ciphertext=%s',self.case.cipher.seal('tokens',closer.group,json.dumps(data).encode()))
            con.execute(DDL.replace('nexus_current_test_pair_refresh_v1','nexus_current_test_pair_refresh_v2'))
            for lane in ('read','write'):
                # Known retained second-round receipts, synthetic fixture only.
                con.execute("INSERT INTO nexus_current_test_pair_refresh_v2.attempts(lane,owner_hash,run_id,deployment_ref,state) VALUES(%s,%s,%s,%s,'complete')",(lane,b'x'*32,'fixture-second-pair-run','e'*40))
            self.retained={table:con.execute('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY lane').fetchall() for table in (TABLE,'nexus_current_test_pair_refresh_v2.attempts')}
        return lambda:CurrentTestPairRefresh(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,target=finite.TARGET,digest_key=finite.KEY,run_id='fixture-third-pair-run',deployment_ref='a'*40,owner=acl.OWNER,journal_round=3,retained_runs=args['retained_runs'])

    def test_third_round_preserves_both_previous_journals_and_three_closed_claims(self):
        factory=self.third_round_fixture();job=factory()
        result=job.execute_once('fixture',transport=self.provider)
        self.assertEqual(result['status'],'CURRENT_TEST_PAIR_REFRESHED_VERIFIED',result)
        with acl.owner() as con:
            for table,before in self.retained.items():self.assertEqual(con.execute('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY lane').fetchall(),before)
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.private_approvals').fetchone(),(3,))
        self.assertEqual(factory().execute_once('fixture',transport=self.provider)['status'],'REFUSED_BEFORE_CLAIM')
        self.assertEqual(self.calls,['read','write','read','write'])

    def test_third_round_rejects_incomplete_prior_round_before_provider(self):
        factory=self.third_round_fixture()
        # Simulate missing historical lane; never delete a real journal.
        with acl.owner() as con:
            con.execute('ALTER TABLE nexus_current_test_pair_refresh_v2.attempts DISABLE TRIGGER retain_attempt')
            con.execute("DELETE FROM nexus_current_test_pair_refresh_v2.attempts WHERE lane='write'")
            con.execute('ALTER TABLE nexus_current_test_pair_refresh_v2.attempts ENABLE TRIGGER retain_attempt')
        self.assertEqual(factory().execute_once('fixture',transport=self.provider)['status'],'REFUSED_BEFORE_CLAIM')
        self.assertEqual(self.calls,['read','write'])

    def fourth_round_fixture(self):
        from current_test_pair_refresh import DDL
        self.assertEqual(self.job().execute_once('fixture',transport=self.provider)['status'],'CURRENT_TEST_PAIR_REFRESHED_VERIFIED')
        closer,args=self.fixture.fourth_expired_fixture();closer.close_expired_unused_once(**args)
        with acl.owner() as con:
            row=con.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s',(closer.group,)).fetchone()
            data=closer.store._open('tokens',closer.group,row);data['expires_at']=(self.fixture.now+timedelta(minutes=5)).isoformat()
            con.execute('UPDATE nexus_oauth_v1.tokens SET key_id=%s,nonce=%s,ciphertext=%s',self.case.cipher.seal('tokens',closer.group,json.dumps(data).encode()))
            for round in (2,3):
                name='nexus_current_test_pair_refresh_v'+str(round)
                con.execute(DDL.replace('nexus_current_test_pair_refresh_v1',name))
                for lane in ('read','write'):con.execute('INSERT INTO '+name+".attempts(lane,owner_hash,run_id,deployment_ref,state) VALUES(%s,%s,%s,%s,'complete')",(lane,b'x'*32,'fixture-retained-pair-'+str(round),'e'*40))
            self.retained={table:con.execute('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY lane').fetchall() for table in (TABLE,'nexus_current_test_pair_refresh_v2.attempts','nexus_current_test_pair_refresh_v3.attempts')}
        return lambda:CurrentTestPairRefresh(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,target=finite.TARGET,digest_key=finite.KEY,run_id='fixture-fourth-pair-run',deployment_ref='b'*40,owner=acl.OWNER,journal_round=4,retained_runs=args['retained_runs'])

    def test_fourth_refresh_retains_three_journals_and_four_closed_claims(self):
        factory=self.fourth_round_fixture();result=factory().execute_once('fixture',transport=self.provider)
        self.assertEqual(result['status'],'CURRENT_TEST_PAIR_REFRESHED_VERIFIED',result)
        with acl.owner() as con:
            for table,before in self.retained.items():self.assertEqual(con.execute('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY lane').fetchall(),before)
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.private_approvals').fetchone(),(4,))
        self.assertEqual(factory().execute_once('fixture',transport=self.provider)['status'],'REFUSED_BEFORE_CLAIM')

    def test_fourth_refresh_refuses_incomplete_prior_pair(self):
        factory=self.fourth_round_fixture()
        with acl.owner() as con:
            con.execute('ALTER TABLE nexus_current_test_pair_refresh_v3.attempts DISABLE TRIGGER retain_attempt')
            con.execute("DELETE FROM nexus_current_test_pair_refresh_v3.attempts WHERE lane='write'")
            con.execute('ALTER TABLE nexus_current_test_pair_refresh_v3.attempts ENABLE TRIGGER retain_attempt')
        self.assertEqual(factory().execute_once('fixture',transport=self.provider)['status'],'REFUSED_BEFORE_CLAIM')
        self.assertEqual(self.calls,['read','write'])


def run():
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Pair))
    print('CURRENT_TEST_PAIR_REFRESH_FIXTURE '+json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),provider_called=False,connected_execution=False)))
    return 0 if result.wasSuccessful() else 1
