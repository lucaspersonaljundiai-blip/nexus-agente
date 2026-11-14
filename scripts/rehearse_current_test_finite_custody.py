"""Native disposable PG18 five-minute custody; no external providers."""
import hashlib,hmac,json,unittest
from datetime import datetime,timedelta,timezone
from dataclasses import replace
from unittest.mock import patch
import rehearse_existing_write_refresh as refreshed
from current_test_finite_custody import CurrentTestCustody,APPROVAL
from nexus_adaptacao.google_calendar_read_policy_pg import SCHEMA_SQL as READ_POLICY
from nexus_adaptacao.google_oauth_pg_storage import _digest
from nexus_adaptacao.google_approved_scheduling_content import ApprovedSchedulingContent,ApprovedCandidateContent

acl=refreshed.acl
TARGET='5511999999999';KEY=b'fixture-contact-digest-key-12345678'


class Custody(unittest.TestCase):
    def setUp(self):
        original=refreshed.integrated.base.fixtures.RenewalPlan.setUp
        def enriched(case):
            original(case);now=datetime.now(timezone.utc)
            rules=ApprovedSchedulingContent('odontologia',frozenset(),0,True,False,frozenset({'odontologia'}),frozenset({'consulta-piloto'}),True,now,now+timedelta(hours=2),
                (ApprovedCandidateContent('slot-fixture',now+timedelta(minutes=30),now+timedelta(minutes=45),frozenset(),'available'),))
            a=case.args['approved'];case.args['approved']=replace(a,content=replace(a.content,scheduling_rules=rules))
        fixture=refreshed.Refresh()
        with patch.object(refreshed.integrated.base.fixtures.RenewalPlan,'setUp',enriched):fixture.setUp()
        self.case=fixture.case
        result=fixture.job().execute('fixture-secret',transport=fixture.provider)
        self.assertEqual(result['status'],'EXISTING_TEST_WRITE_REFRESHED_VERIFIED',result)
        fields=self.case.fields;scoped=dict(fields,professional_id='profissional-piloto',unit_id='unidade-piloto',calendar_timezone='America/Sao_Paulo')
        with acl.owner() as con:
            con.execute('DROP SCHEMA IF EXISTS nexus_calendar_policy_v1 CASCADE');con.execute(READ_POLICY)
            now=con.execute('SELECT clock_timestamp()').fetchone()[0];self.now=now
            rh=_digest(self.case.index,'calendar-read-policy-binding',list(fields.values()))
            envelope=self.case.cipher.seal('calendar-read-policy',rh,json.dumps(scoped).encode())
            con.execute('INSERT INTO nexus_calendar_policy_v1.policies VALUES(%s,1,%s,true,true,false,false,%s,%s,%s)',(rh,now+timedelta(hours=1),*envelope))
            digest=hmac.new(KEY,('family_contact\0'+fields['clinic_id']+'\0'+TARGET).encode(),hashlib.sha256).hexdigest()
            acl.insert(con,'public.nexus_family_pilot_contacts',dict(clinic_id=fields['clinic_id'],role='PAI',contact_digest=digest,consent_confirmed=True))
            acl.insert(con,'public.nexus_family_pilot_window',dict(clinic_id=fields['clinic_id'],opens_at=now-timedelta(minutes=20),closes_at=now-timedelta(minutes=15),duration_seconds=300))
    def job(self):return CurrentTestCustody(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,target=TARGET,digest_key=KEY,run_id='fixture-solo-run-0001',deployment_ref='d'*40,owner=acl.OWNER)
    def prepare(self,job):return job.prepare_once(opens_at=self.now+timedelta(minutes=4))
    def test_known_commit_and_live_heartbeat_preserve_authority(self):
        before=self.case.state();job=self.job();receipt=self.prepare(job)
        self.assertEqual(receipt['status'],'CURRENT_TEST_FINITE_CUSTODY_PREPARED')
        ready=job.heartbeat();self.assertLessEqual(ready,self.now+timedelta(seconds=40))
        self.assertEqual(self.case.state(),before)
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT read_authorized,write_authorized,execution_claim_nonce IS NOT NULL FROM '+APPROVAL).fetchone(),(True,True,True))
            self.assertEqual(con.execute('SELECT duration_seconds FROM public.nexus_family_pilot_window_history WHERE run_id=%s',(job.run_id,)).fetchone(),(300,))
    def test_same_process_and_new_process_cannot_repeat(self):
        job=self.job();self.prepare(job)
        with self.assertRaises(PermissionError):self.prepare(job)
        with self.assertRaises(PermissionError):self.prepare(self.job())
    def test_revoked_contact_or_changed_authority_stops_heartbeat(self):
        job=self.job();self.prepare(job);job.heartbeat()
        with acl.owner() as con:con.execute('UPDATE public.nexus_family_pilot_contacts SET consent_confirmed=false')
        with self.assertRaises(Exception):job.heartbeat()
    def test_policy_revocation_stops_heartbeat(self):
        job=self.job();self.prepare(job)
        with acl.owner() as con:con.execute('UPDATE nexus_google_write_policy_v1.policies SET revoked=true')
        with self.assertRaises(Exception):job.heartbeat()
    def test_short_access_token_refused_before_any_custody_commit(self):
        job=self.job()
        with acl.owner() as con:
            row=con.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s',(job.write,)).fetchone()
            data,reference,_=job.vault._decode_fields(self.case.fields,row)
            data['expires_at']=(self.now+timedelta(minutes=6)).isoformat()
            con.execute('UPDATE nexus_google_write_oauth_v1.credentials SET key_id=%s,nonce=%s,ciphertext=%s',self.case.cipher.seal('google-write-credential-v1',job.write+reference,json.dumps(data).encode()))
        with self.assertRaisesRegex(PermissionError,'tokens must cover full run'):self.prepare(job)
        with acl.owner() as con:self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(0,))
    def test_missing_heartbeat_blocks_runtime_admission(self):
        job=self.job();self.prepare(job);job.heartbeat()
        with acl.owner() as con:con.execute("UPDATE nexus_pilot_refresh_v1.fences SET refresh_ready_until=clock_timestamp()-interval '1 second'")
        with self.assertRaises(Exception):
            with job.gate.operation(kind='request'):self.fail('Stale custody admitted a request')
    def test_acl_expansion_stops_heartbeat(self):
        job=self.job();self.prepare(job)
        with acl.owner() as con:con.execute('GRANT UPDATE ON morpheus_changes_v1.applied_events TO nexus_pilot_runtime_v1')
        with self.assertRaises(Exception):job.heartbeat()
    def test_read_positive_infinity_is_projected_without_extending_custody(self):
        with acl.owner() as con:con.execute("UPDATE nexus_calendar_policy_v1.policies SET valid_until='infinity'")
        job=self.job();self.prepare(job);ready=job.heartbeat()
        self.assertLess(ready,job.closes)
    def test_foreign_recipient_refused_before_private_approval(self):
        job=self.job();job.target_digest='0'*64
        with self.assertRaises(PermissionError):self.prepare(job)
        with acl.owner() as con:self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(0,))
    def test_changed_code_stops_heartbeat(self):
        job=self.job();self.prepare(job)
        with patch('current_test_finite_custody.code_digest',return_value='0'*64),self.assertRaises(Exception):job.heartbeat()
    def test_lost_postcommit_readback_never_restarts(self):
        job=self.job()
        with patch.object(job,'verify_current',side_effect=PermissionError('fixture lost readback')):
            with self.assertRaises(PermissionError):self.prepare(job)
        self.assertTrue(job.commit_attempted);self.assertFalse(job.armed)
        with self.assertRaises(PermissionError):self.prepare(self.job())
    def test_fresh_login_required_and_existing_history_preserved(self):
        from nexus_adaptacao.google_operator_login_pg import _session
        with acl.owner() as con:
            row=con.execute('SELECT session_hash,key_id,nonce,ciphertext FROM nexus_operator_v1.sessions').fetchone()
            payload=self.case.cipher.open('operator-session',bytes(row[0]),row[1:]);data=json.loads(payload)
            data['authenticated_at']=(self.now-timedelta(minutes=10)).isoformat()
            con.execute('UPDATE nexus_operator_v1.sessions SET key_id=%s,nonce=%s,ciphertext=%s',self.case.cipher.seal('operator-session',bytes(row[0]),json.dumps(data).encode()))
        with self.assertRaises(PermissionError):self.prepare(self.job())
        with acl.owner() as con:self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(0,))


def run():
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Custody))
    print('CURRENT_TEST_FINITE_CUSTODY_FIXTURE '+json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),provider_called=False,connected_execution=False)))
    return 0 if result.wasSuccessful() else 1
