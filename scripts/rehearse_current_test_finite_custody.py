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
    def test_confirmation_guard_with_actual_restricted_columns(self):
        import psycopg
        from types import SimpleNamespace
        from nexus_adaptacao.family_ephemeral_recipient import EphemeralRecipientHandoff
        clinic=self.case.fields['clinic_id'];contact=self.job().target_digest;event='a'*64
        with acl.owner() as con:
            acl.insert(con,'public.nexus_family_pilot_bookings',dict(clinic_id=clinic,slot_id='fixture-slot',contact_digest=contact,role='PAI',motive='fixture',visit_kind='fixture',exams='fixture'))
            acl.insert(con,'public.nexus_family_pilot_events',dict(clinic_id=clinic,event_digest=event,sender_digest=contact,reply_text='',delivery_state='none'))
            acl.insert(con,'public.nexus_family_calendar_writes',dict(clinic_id=clinic,operation_id='fixture-operation',booking_id='fixture-booking',slot_id='fixture-slot',contact_digest=contact,source_event_digest=event,binding_json=json.dumps(dict(source_event_digest=event)),fingerprint='b'*64,state='staged'))
        from psycopg import sql
        with acl.owner() as con:
            con.execute(sql.SQL('REVOKE SELECT ON public.nexus_family_calendar_writes FROM {}').format(sql.Identifier(acl.ROLE)))
            columns=con.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes'").fetchall()
            for (column,) in columns:
                con.execute(sql.SQL('REVOKE SELECT ({}) ON public.nexus_family_calendar_writes FROM {}').format(sql.Identifier(column),sql.Identifier(acl.ROLE)))
            con.execute(sql.SQL('GRANT SELECT (clinic_id,operation_id,contact_digest,state,binding_json) ON public.nexus_family_calendar_writes TO {}').format(sql.Identifier(acl.ROLE)))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege),acl.runtime() as con:
            con.execute('SELECT source_event_digest FROM public.nexus_family_calendar_writes')
        handoff=object.__new__(EphemeralRecipientHandoff)
        handoff._worker=SimpleNamespace(_provider=SimpleNamespace(connect=acl.runtime,_config=lambda *args:None))
        entry=dict(clinic=clinic,operation='fixture-operation',contact=contact,event=event,role='PAI')
        handoff._current(entry,'staged')
        with self.assertRaises(PermissionError):handoff._current(dict(entry,event='c'*64),'staged')

    def test_audio_asset_survives_24_hours_but_not_29_days(self):
        from nexus_adaptacao import nia_audio as audio
        clip=audio.approved_catalog().clip(1)
        with acl.owner() as con:
            con.execute(audio.ASSET_SCHEMA_SQL)
            con.execute("INSERT INTO public.nexus_nia_audio_assets_v1(phone_id,clip_id,asset_sha256,asset_size,state,media_id,attempted_at,updated_at) VALUES(%s,%s,%s,%s,'ready',%s,clock_timestamp()-interval '25 hours',clock_timestamp()-interval '25 hours')",(audio.PHONE,clip.clip_id,clip.sha256,clip.size,'123456789'))
        registry=audio.MediaRegistry(acl.owner)
        self.assertEqual(registry.lookup(clip),'123456789')
        with acl.owner() as con:con.execute("UPDATE public.nexus_nia_audio_assets_v1 SET updated_at=clock_timestamp()-interval '30 days'")
        with self.assertRaises(audio.AudioRejected):registry.lookup(clip)

    def test_heartbeat_waits_for_resource_before_fence_or_contact_lock(self):
        import threading,time
        from nexus_adaptacao.google_occupancy_identity import occupancy_lock_key,SHARED_OCCUPANCY_LOCK_SQL
        job=self.job();self.prepare(job)
        original=job._lock_live_occupancy;entered=threading.Event();done=[];worker_pid=[]
        def start(cur):
            worker_pid.append(cur.connection.info.backend_pid);entered.set();return original(cur)
        job._lock_live_occupancy=start
        def heartbeat():
            try:done.append(job.heartbeat())
            except BaseException as exc:done.append(exc)
        with acl.owner() as writer:
            writer.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(self.case.fields['clinic_id'],'profissional-piloto'),))
            writer.execute('SELECT role FROM public.nexus_family_pilot_contacts WHERE clinic_id=%s FOR UPDATE',(self.case.fields['clinic_id'],))
            thread=threading.Thread(target=heartbeat);thread.start();self.assertTrue(entered.wait(2))
            until=time.monotonic()+2;waiting=False
            while time.monotonic()<until:
                waiting=writer.execute("SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid=%s AND locktype='advisory' AND NOT granted)",(worker_pid[0],)).fetchone()[0]
                if waiting:break
                time.sleep(.01)
            self.assertTrue(waiting)
            # Would fail with the old fence-first heartbeat order.
            writer.execute('SELECT group_id FROM nexus_pilot_refresh_v1.fences FOR UPDATE NOWAIT')
        thread.join(6);self.assertFalse(thread.is_alive());self.assertEqual(len(done),1)
        if isinstance(done[0],BaseException):raise done[0]

    def replace_configuration(self,*,change_eligibility=False,revision_gap=1):
        from nexus_adaptacao.google_approved_service_config_pg import _canonical,_content_data,_instant
        job=self.job();store=job.store
        with acl.owner() as con:
            row=con.execute('SELECT revision,key_id,nonce,ciphertext FROM nexus_approved_service_config_v1.revisions ORDER BY revision DESC LIMIT 1').fetchone()
            payload=store._open('approved-service-config-v1',self.case.ch,row[1:])
            content=payload['content'];rules=content['scheduling_rules']
            rules['candidates'][0]['start']=(self.now+timedelta(minutes=45)).isoformat(timespec='microseconds')
            rules['candidates'][0]['end']=(self.now+timedelta(minutes=60)).isoformat(timespec='microseconds')
            if change_eligibility:rules['requires_human_approval']=True
            payload.update(revision=row[0]+revision_gap,supersedes_revision=row[0],approved_at=_instant(self.now))
            raw=_canonical(payload).encode();digest=hashlib.sha256(raw).digest()
            con.execute('INSERT INTO nexus_approved_service_config_v1.revisions(binding_hash,revision,source_ref,config_digest,valid_from,valid_until,approved_at,supersedes_revision,key_id,nonce,ciphertext) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(self.case.ch,payload['revision'],payload['source_ref'],digest,datetime.fromisoformat(content['effective_from']),datetime.fromisoformat(content['valid_until']),self.now,row[0],*self.case.cipher.seal('approved-service-config-v1',self.case.ch,raw)))
            con.execute('UPDATE nexus_approved_service_config_v1.heads SET revision=%s WHERE binding_hash=%s',(payload['revision'],self.case.ch))
    def test_immediate_approved_slot_replacement_rebinds_without_expiry_extension(self):
        with acl.owner() as con:
            old=con.execute('SELECT revision,valid_until FROM nexus_operator_pilot_scope_v1.scopes').fetchone()
            policy=con.execute('SELECT row_to_json(p)::text FROM nexus_google_write_policy_v1.policies p').fetchall()
        self.replace_configuration();job=self.job();receipt=self.prepare(job);job.heartbeat()
        self.assertTrue(receipt['scope_config_pin_updated'])
        with acl.owner() as con:
            new=con.execute('SELECT revision,valid_until FROM nexus_operator_pilot_scope_v1.scopes').fetchone()
            self.assertGreater(new[0],old[0]);self.assertEqual(new[1],old[1])
            self.assertEqual(con.execute('SELECT row_to_json(p)::text FROM nexus_google_write_policy_v1.policies p').fetchall(),policy)
    def test_aborted_sequence_gap_keeps_exact_immediate_predecessor(self):
        self.replace_configuration(revision_gap=3)
        job=self.job();receipt=self.prepare(job);job.heartbeat()
        self.assertTrue(receipt['scope_config_pin_updated'])
    def test_two_committed_replacements_cannot_skip_scope_predecessor(self):
        self.replace_configuration();self.replace_configuration()
        with self.assertRaises(PermissionError):self.prepare(self.job())
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(0,))
    def test_changed_approval_semantics_cannot_rebind(self):
        self.replace_configuration(change_eligibility=True)
        with acl.owner() as con:old=con.execute('SELECT row_to_json(s)::text FROM nexus_operator_pilot_scope_v1.scopes s').fetchall()
        with self.assertRaises(PermissionError):self.prepare(self.job())
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT row_to_json(s)::text FROM nexus_operator_pilot_scope_v1.scopes s').fetchall(),old)
            self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(0,))
    def test_known_commit_and_live_heartbeat_preserve_authority(self):
        before=self.case.state();job=self.job();receipt=self.prepare(job)
        self.assertEqual(receipt['status'],'CURRENT_TEST_FINITE_CUSTODY_PREPARED')
        ready=job.heartbeat();self.assertLessEqual(ready,self.now+timedelta(seconds=40))
        self.assertEqual(self.case.state(),before)
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT read_authorized,write_authorized,execution_claim_nonce IS NOT NULL FROM '+APPROVAL).fetchone(),(True,True,True))
            self.assertEqual(con.execute('SELECT duration_seconds FROM public.nexus_family_pilot_window_history WHERE run_id=%s',(job.run_id,)).fetchone(),(300,))
    def test_genuinely_empty_target_creates_one_retained_initial_window(self):
        with acl.owner() as con:con.execute('DELETE FROM public.nexus_family_pilot_window')
        job=self.job();self.prepare(job);job.heartbeat()
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM public.nexus_family_pilot_window_history WHERE clinic_id=%s',(self.case.fields['clinic_id'],)).fetchone(),(1,))
            self.assertEqual(con.execute('SELECT previous_run_id,duration_seconds FROM public.nexus_family_pilot_window_history WHERE run_id=%s',(job.run_id,)).fetchone(),(None,300))
        with self.assertRaises(PermissionError):self.prepare(self.job())
    def test_initial_window_is_admitted_only_by_exact_runtime_rls_run_and_group(self):
        from psycopg import sql
        from current_test_finite_custody import common
        from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
        with acl.owner() as con:con.execute('DELETE FROM public.nexus_family_pilot_window')
        job=self.job();self.prepare(job);job.heartbeat()
        source=(common.scope.ROOT/common.scope.ACL_PATH).read_text()
        start=source.index('ALTER TABLE nexus_pilot_refresh_v1.fences ENABLE ROW LEVEL SECURITY;')
        end=source.index('ALTER TABLE public.nexus_family_cancel_confirmations ENABLE ROW LEVEL SECURITY;')
        policies=source[start:end]
        for key,value in (('approved_clinic_id',self.case.fields['clinic_id']),('approved_run_id',job.run_id),('approved_group_hex',job.group.hex())):
            policies=policies.replace(":'"+key+"'",sql.Literal(value).as_string())
        with acl.owner() as con:
            con.execute('GRANT USAGE ON SCHEMA public,nexus_pilot_refresh_v1 TO nexus_pilot_runtime_v1; GRANT SELECT ON nexus_pilot_refresh_v1.fences,public.nexus_family_pilot_window,public.nexus_family_pilot_window_history TO nexus_pilot_runtime_v1; GRANT UPDATE(lock_anchor) ON nexus_pilot_refresh_v1.fences TO nexus_pilot_runtime_v1; GRANT SELECT,INSERT,DELETE ON nexus_pilot_refresh_v1.operations TO nexus_pilot_runtime_v1')
            con.execute(policies)
        def gate(run_id=job.run_id,group=job.group):return PostgresPilotRefreshFence(connect=acl.runtime,group_id=group,clinic_id=self.case.fields['clinic_id'],run_id=run_id,principal=acl.ROLE,enabled=True)
        with gate().operation(kind='request') as generation:self.assertEqual(generation,1)
        for other in (gate(run_id='fixture-foreign-run-0001'),gate(group=b'z'*32)):
            with self.assertRaises(Exception):
                with other.operation(kind='request'):self.fail('Foreign finite authority admitted')
    def test_missing_projection_with_history_is_not_reinitialized(self):
        with acl.owner() as con:
            con.execute('DELETE FROM public.nexus_family_pilot_window')
            acl.insert(con,'public.nexus_family_pilot_window_history',dict(run_id='fixture-prior-history-0001',clinic_id=self.case.fields['clinic_id'],opens_at=self.now-timedelta(minutes=20),closes_at=self.now-timedelta(minutes=15),duration_seconds=300,source_created_at=self.now-timedelta(minutes=30),previous_run_id=None,actor_id='fixture',approval_id='fixture',reason='retained fixture',recorded_at=self.now))
        with self.assertRaisesRegex(PermissionError,'retained history'):self.prepare(self.job())
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM public.nexus_family_pilot_window').fetchone(),(0,))
            self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(0,))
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


    def expired_fixture(self,claimed=True):
        from contextlib import contextmanager
        job=self.job()
        @contextmanager
        def rollback_only():
            con=acl.owner()
            try:yield con
            finally:con.rollback();con.close()
        job.connect=rollback_only
        with self.assertRaises(PermissionError):self.prepare(job)
        old_run='fixture-expired-run-0001';opens=self.now-timedelta(minutes=15);closes=opens+timedelta(minutes=5)
        with acl.owner() as con:
            with con.cursor() as cur:job._short_constraint(cur)
            acl.insert(con,'public.nexus_family_pilot_window_history',dict(run_id=old_run,clinic_id=self.case.fields['clinic_id'],opens_at=opens,closes_at=closes,duration_seconds=300,source_created_at=opens-timedelta(minutes=1),previous_run_id=None,actor_id='fixture',approval_id='fixture',reason='retained expired fixture',recorded_at=opens))
            row=dict(job.row,run_id=old_run,valid_from=opens-timedelta(minutes=1),approved_until=closes,run_opens_at=opens,run_closes_at=closes,authority_valid_until=closes+timedelta(seconds=90),execution_claimed_at=opens if claimed else None,execution_claim_nonce=job.claim if claimed else None)
            acl.insert(con,APPROVAL,row)
            con.execute('UPDATE public.nexus_family_pilot_window SET active_run_id=%s,opens_at=%s,closes_at=%s',(old_run,opens,closes))
            acl.insert(con,'nexus_pilot_refresh_v1.fences',dict(group_id=job.group,clinic_id=self.case.fields['clinic_id'],run_id=old_run,generation=1,state='RUNNING',authority_until=closes,refresh_ready_until=closes,custodian_nonce=job.nonce,read_refresh_authorized=True,write_refresh_authorized=True))
        job=self.job();job.run_id=old_run
        return job,dict(expected_opens_at=opens,expected_closes_at=closes,expected_deployment_ref='d'*40)

    def test_expired_unused_closure_retains_consumed_approval_and_history(self):
        job,args=self.expired_fixture();receipt=job.close_expired_unused_once(**args)
        self.assertEqual(receipt['status'],'CURRENT_TEST_EXPIRED_UNUSED_CLOSED')
        self.assertFalse(receipt['new_run_authorized'])
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT state,generation FROM nexus_pilot_refresh_v1.fences').fetchone(),('CLOSED',2))
            self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(1,))
        with self.assertRaises(PermissionError):job.close_expired_unused_once(**args)
        another=self.job();another.run_id=job.run_id
        with self.assertRaises(PermissionError):another.close_expired_unused_once(**args)

    def test_live_custody_cannot_be_reconciled_as_expired(self):
        job=self.job();self.prepare(job);job.heartbeat();another=self.job()
        with self.assertRaises(PermissionError):another.close_expired_unused_once(expected_opens_at=job.opens,expected_closes_at=job.closes,expected_deployment_ref='d'*40)

    def test_unknown_custody_is_not_reset(self):
        job,args=self.expired_fixture()
        with acl.owner() as con:con.execute("UPDATE nexus_pilot_refresh_v1.fences SET state='UNKNOWN',owner_nonce=repeat('f',64),maintenance_until=clock_timestamp()")
        with self.assertRaises(PermissionError):job.close_expired_unused_once(**args)

    def test_foreign_deployment_cannot_close_retained_custody(self):
        job,args=self.expired_fixture();args['expected_deployment_ref']='e'*40
        with self.assertRaises(PermissionError):job.close_expired_unused_once(**args)

    def test_unclaimed_approval_is_not_reconciled_as_consumed(self):
        job,args=self.expired_fixture(claimed=False)
        with self.assertRaises(PermissionError):job.close_expired_unused_once(**args)


    def next_fixture(self,close=True):
        from current_test_finite_custody import NextCurrentTestCustody,common
        from psycopg import sql
        previous,args=self.expired_fixture()
        if close:previous.close_expired_unused_once(**args)
        source=(common.scope.ROOT/common.scope.ACL_PATH).read_text()
        policies=source[source.index('ALTER TABLE nexus_pilot_refresh_v1.fences ENABLE ROW LEVEL SECURITY;'):source.index('-- Existing immutable trigger')]
        for key,value in (('approved_clinic_id',self.case.fields['clinic_id']),('approved_run_id',previous.run_id),('approved_group_hex',previous.group.hex())):
            policies=policies.replace(":'"+key+"'",sql.Literal(value).as_string())
        with acl.owner() as con:
            con.execute(policies)
            con.execute('GRANT USAGE ON SCHEMA public,nexus_pilot_refresh_v1 TO nexus_pilot_runtime_v1; GRANT SELECT ON nexus_pilot_refresh_v1.fences,public.nexus_family_pilot_window,public.nexus_family_pilot_window_history TO nexus_pilot_runtime_v1; GRANT UPDATE(lock_anchor) ON nexus_pilot_refresh_v1.fences TO nexus_pilot_runtime_v1; GRANT SELECT,INSERT,DELETE ON nexus_pilot_refresh_v1.operations TO nexus_pilot_runtime_v1')
        job=NextCurrentTestCustody(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,target=TARGET,digest_key=KEY,run_id='fixture-next-run-0002',deployment_ref='e'*40,owner=acl.OWNER,previous_run_id=previous.run_id,previous_deployment_ref='d'*40)
        return job,previous

    def test_next_run_retains_consumed_approval_and_old_runtime_is_denied(self):
        from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
        job,previous=self.next_fixture();self.prepare(job);job.heartbeat()
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(2,))
            self.assertEqual(con.execute('SELECT previous_run_id FROM public.nexus_family_pilot_window_history WHERE run_id=%s',(job.run_id,)).fetchone(),(previous.run_id,))
        def gate(run):return PostgresPilotRefreshFence(connect=acl.runtime,group_id=job.group,clinic_id=self.case.fields['clinic_id'],run_id=run,principal=acl.ROLE,enabled=True)
        with gate(job.run_id).operation(kind='request') as generation:self.assertEqual(generation,3)
        with self.assertRaises(Exception):
            with gate(previous.run_id).operation(kind='request'):self.fail('Old run admitted')

    def test_next_run_refuses_unreconciled_predecessor(self):
        job,_=self.next_fixture(close=False)
        with self.assertRaises(PermissionError):self.prepare(job)

    def test_next_run_refuses_foreign_runtime_policy_role(self):
        job,_=self.next_fixture()
        with acl.owner() as con:con.execute('ALTER POLICY pilot_runtime_history_read ON public.nexus_family_pilot_window_history TO PUBLIC')
        with self.assertRaises(PermissionError):self.prepare(job)
        with acl.owner() as con:self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(1,))


    def test_runtime_authority_projects_positive_infinity_to_existing_session(self):
        from nexus_adaptacao.family_current_read_authority_pg import _SQL
        from nexus_adaptacao.google_oauth_pg_storage import _digest
        job=self.job();rh=_digest(self.case.index,'calendar-read-policy-binding',list(self.case.fields.values()))
        with acl.owner() as con,con.cursor() as cur:
            session=con.execute('SELECT session_hash,expires_at FROM nexus_operator_v1.sessions WHERE NOT revoked').fetchone()
            con.execute("UPDATE nexus_calendar_policy_v1.policies SET valid_until='infinity'")
            import psycopg
            raw=_SQL.replace("CASE WHEN pol.valid_until='infinity'\n THEN s.expires_at ELSE pol.valid_until END",'pol.valid_until')
            cur.execute(raw,(rh,job.group,bytes(session[0])))
            with self.assertRaises(psycopg.DataError):cur.fetchone()
            cur.execute(_SQL,(rh,job.group,bytes(session[0])));row=cur.fetchone()
            self.assertEqual(len(row),24);self.assertEqual(row[12],session[1]);self.assertEqual(row[12],row[1])
            finite=self.now+timedelta(minutes=20)
            con.execute('UPDATE nexus_calendar_policy_v1.policies SET valid_until=%s',(finite,))
            cur.execute(_SQL,(rh,job.group,bytes(session[0])))
            self.assertEqual(cur.fetchone()[12],finite)


    def second_expired_fixture(self):
        from contextlib import contextmanager
        job,previous=self.next_fixture()
        @contextmanager
        def rollback_only():
            con=acl.owner()
            try:yield con
            finally:con.rollback();con.close()
        job.connect=rollback_only
        with self.assertRaises(PermissionError):self.prepare(job)
        opens=self.now-timedelta(minutes=8);closes=opens+timedelta(minutes=5)
        with acl.owner() as con:
            acl.insert(con,'public.nexus_family_pilot_window_history',dict(run_id=job.run_id,clinic_id=self.case.fields['clinic_id'],opens_at=opens,closes_at=closes,duration_seconds=300,source_created_at=opens-timedelta(minutes=1),previous_run_id=previous.run_id,actor_id='fixture',approval_id='fixture',reason='second retained expired fixture',recorded_at=opens))
            row=dict(job.row,valid_from=opens-timedelta(minutes=1),approved_until=closes,run_opens_at=opens,run_closes_at=closes,authority_valid_until=closes+timedelta(seconds=90),execution_claimed_at=opens)
            acl.insert(con,APPROVAL,row)
            con.execute('UPDATE public.nexus_family_pilot_window SET active_run_id=%s,opens_at=%s,closes_at=%s',(job.run_id,opens,closes))
            con.execute("UPDATE nexus_pilot_refresh_v1.fences SET run_id=%s,generation=3,state='RUNNING',owner_nonce=NULL,maintenance_until=NULL,authority_until=%s,refresh_ready_until=%s,custodian_nonce=%s,read_refresh_authorized=true,write_refresh_authorized=true",(job.run_id,closes,closes,job.nonce))
            with con.cursor() as cur:job._prepare_runtime_scope(cur)
        closer=self.job();closer.run_id=job.run_id
        chain=((previous.run_id,'d'*40),(job.run_id,'e'*40))
        return closer,dict(expected_opens_at=opens,expected_closes_at=closes,expected_deployment_ref='e'*40,retained_runs=chain)

    def test_second_expired_closure_preserves_both_consumed_claims(self):
        closer,args=self.second_expired_fixture();closer.close_expired_unused_once(**args)
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT state,generation FROM nexus_pilot_refresh_v1.fences').fetchone(),('CLOSED',4))
            self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(2,))

    def test_second_closure_refuses_incorrect_earlier_deployment(self):
        closer,args=self.second_expired_fixture();chain=args['retained_runs']
        args['retained_runs']=((chain[0][0],'f'*40),chain[1])
        with self.assertRaises(PermissionError):closer.close_expired_unused_once(**args)

    def test_third_run_retains_both_predecessors_and_advances_generation(self):
        from current_test_finite_custody import NextCurrentTestCustody
        closer,args=self.second_expired_fixture();closer.close_expired_unused_once(**args)
        job=NextCurrentTestCustody(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,target=TARGET,digest_key=KEY,run_id='fixture-third-run-0003',deployment_ref='f'*40,owner=acl.OWNER,previous_run_id=closer.run_id,previous_deployment_ref='e'*40,retained_runs=args['retained_runs'])
        self.prepare(job);job.heartbeat()
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(3,))
            self.assertEqual(con.execute('SELECT generation FROM nexus_pilot_refresh_v1.fences').fetchone(),(5,))


    def third_expired_fixture(self):
        from contextlib import contextmanager
        from current_test_finite_custody import NextCurrentTestCustody
        closer,args=self.second_expired_fixture();closer.close_expired_unused_once(**args)
        job=NextCurrentTestCustody(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,target=TARGET,digest_key=KEY,run_id='fixture-third-run-0003',deployment_ref='f'*40,owner=acl.OWNER,previous_run_id=closer.run_id,previous_deployment_ref='e'*40,retained_runs=args['retained_runs'])
        @contextmanager
        def rollback_only():
            con=acl.owner()
            try:yield con
            finally:con.rollback();con.close()
        job.connect=rollback_only
        with self.assertRaises(PermissionError):self.prepare(job)
        opens=self.now-timedelta(minutes=8);closes=opens+timedelta(minutes=5)
        with acl.owner() as con:
            acl.insert(con,'public.nexus_family_pilot_window_history',dict(run_id=job.run_id,clinic_id=self.case.fields['clinic_id'],opens_at=opens,closes_at=closes,duration_seconds=300,source_created_at=opens-timedelta(minutes=1),previous_run_id=closer.run_id,actor_id='fixture',approval_id='fixture',reason='third retained expired fixture',recorded_at=opens))
            row=dict(job.row,valid_from=opens-timedelta(minutes=1),approved_until=closes,run_opens_at=opens,run_closes_at=closes,authority_valid_until=closes+timedelta(seconds=90),execution_claimed_at=opens)
            acl.insert(con,APPROVAL,row)
            con.execute('UPDATE public.nexus_family_pilot_window SET active_run_id=%s,opens_at=%s,closes_at=%s',(job.run_id,opens,closes))
            con.execute("UPDATE nexus_pilot_refresh_v1.fences SET run_id=%s,generation=5,state='RUNNING',owner_nonce=NULL,maintenance_until=NULL,authority_until=%s,refresh_ready_until=%s,custodian_nonce=%s,read_refresh_authorized=true,write_refresh_authorized=true",(job.run_id,closes,closes,job.nonce))
            with con.cursor() as cur:job._prepare_runtime_scope(cur)
        final=self.job();final.run_id=job.run_id
        chain=args['retained_runs']+((job.run_id,'f'*40),)
        return final,dict(expected_opens_at=opens,expected_closes_at=closes,expected_deployment_ref='f'*40,retained_runs=chain)

    def test_third_expired_closure_retains_three_claims_and_history(self):
        closer,args=self.third_expired_fixture();closer.close_expired_unused_once(**args)
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT state,generation FROM nexus_pilot_refresh_v1.fences').fetchone(),('CLOSED',6))
            self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(3,))
            self.assertEqual(con.execute('SELECT count(*) FROM public.nexus_family_pilot_window_history').fetchone(),(3,))

    def test_third_closure_refuses_foreign_historical_deployment(self):
        closer,args=self.third_expired_fixture();chain=args['retained_runs']
        args['retained_runs']=((chain[0][0],'a'*40),)+chain[1:]
        with self.assertRaises(PermissionError):closer.close_expired_unused_once(**args)
        with acl.owner() as con:self.assertEqual(con.execute('SELECT state,generation FROM nexus_pilot_refresh_v1.fences').fetchone(),('RUNNING',5))

    def test_fourth_ten_minute_run_migrates_exact_constraints_and_retains_history(self):
        from current_test_finite_custody import FourthTenMinuteCustody
        closer,args=self.third_expired_fixture();closer.close_expired_unused_once(**args)
        job=FourthTenMinuteCustody(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,target=TARGET,digest_key=KEY,run_id='fixture-fourth-run-0004',deployment_ref='a'*40,owner=acl.OWNER,previous_run_id=closer.run_id,previous_deployment_ref='f'*40,retained_runs=args['retained_runs'])
        self.prepare(job);job.heartbeat()
        self.assertEqual((job.closes-job.opens).total_seconds(),600)
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT duration_seconds FROM public.nexus_family_pilot_window').fetchone(),(600,))
            self.assertEqual(con.execute('SELECT duration_seconds FROM public.nexus_family_pilot_window_history ORDER BY recorded_at').fetchall(),[(300,),(300,),(300,),(600,)])
            self.assertEqual(con.execute('SELECT generation FROM nexus_pilot_refresh_v1.fences').fetchone(),(7,))


    def fourth_expired_fixture(self):
        from contextlib import contextmanager
        from current_test_finite_custody import FourthTenMinuteCustody,FourthExpiredTenMinuteCustody
        closer,args=self.third_expired_fixture();closer.close_expired_unused_once(**args)
        options=dict(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,target=TARGET,digest_key=KEY,run_id='fixture-fourth-run-0004',deployment_ref='a'*40,owner=acl.OWNER)
        job=FourthTenMinuteCustody(previous_run_id=closer.run_id,previous_deployment_ref='f'*40,retained_runs=args['retained_runs'],**options)
        @contextmanager
        def rollback_only():
            con=acl.owner()
            try:yield con
            finally:con.rollback();con.close()
        job.connect=rollback_only
        with self.assertRaises(PermissionError):self.prepare(job)
        opens=self.now-timedelta(minutes=12);closes=opens+timedelta(minutes=10)
        with acl.owner() as con:
            with con.cursor() as cur:job._short_constraint(cur)
            acl.insert(con,'public.nexus_family_pilot_window_history',dict(run_id=job.run_id,clinic_id=self.case.fields['clinic_id'],opens_at=opens,closes_at=closes,duration_seconds=600,source_created_at=opens-timedelta(minutes=1),previous_run_id=closer.run_id,actor_id='fixture',approval_id='fixture',reason='fourth expired fixture',recorded_at=opens))
            row=dict(job.row,valid_from=opens-timedelta(minutes=1),approved_until=closes,run_opens_at=opens,run_closes_at=closes,authority_valid_until=closes+timedelta(seconds=90),execution_claimed_at=opens)
            acl.insert(con,APPROVAL,row)
            con.execute('UPDATE public.nexus_family_pilot_window SET active_run_id=%s,opens_at=%s,closes_at=%s,duration_seconds=600',(job.run_id,opens,closes))
            con.execute("UPDATE nexus_pilot_refresh_v1.fences SET run_id=%s,generation=7,state='RUNNING',owner_nonce=NULL,maintenance_until=NULL,authority_until=%s,refresh_ready_until=%s,custodian_nonce=%s,read_refresh_authorized=true,write_refresh_authorized=true",(job.run_id,closes,closes,job.nonce))
            with con.cursor() as cur:job._prepare_runtime_scope(cur)
        chain=args['retained_runs']+((job.run_id,'a'*40),)
        return FourthExpiredTenMinuteCustody(**options),dict(expected_opens_at=opens,expected_closes_at=closes,expected_deployment_ref='a'*40,retained_runs=chain)

    def test_fourth_ten_minute_closure_retains_four_claims(self):
        closer,args=self.fourth_expired_fixture();closer.close_expired_unused_once(**args)
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT state,generation FROM nexus_pilot_refresh_v1.fences').fetchone(),('CLOSED',8))
            self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(4,))
        with self.assertRaises(PermissionError):closer.close_expired_unused_once(**args)

    def test_fifth_ten_minute_run_retains_mixed_history(self):
        from current_test_finite_custody import FifthTenMinuteCustody
        closer,args=self.fourth_expired_fixture();closer.close_expired_unused_once(**args)
        job=FifthTenMinuteCustody(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,target=TARGET,digest_key=KEY,run_id='fixture-fifth-run-0005',deployment_ref='b'*40,owner=acl.OWNER,previous_run_id=closer.run_id,previous_deployment_ref='a'*40,retained_runs=args['retained_runs'])
        self.prepare(job);job.heartbeat()
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT generation FROM nexus_pilot_refresh_v1.fences').fetchone(),(9,))
            self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(5,))
            self.assertEqual(con.execute('SELECT duration_seconds FROM public.nexus_family_pilot_window').fetchone(),(600,))

    def test_fourth_closure_refuses_wrong_duration_without_mutation(self):
        from current_test_finite_custody import CurrentTestCustody
        closer,args=self.fourth_expired_fixture();closer.duration_seconds=300
        with self.assertRaises(PermissionError):closer.close_expired_unused_once(**args)
        with acl.owner() as con:self.assertEqual(con.execute('SELECT state,generation FROM nexus_pilot_refresh_v1.fences').fetchone(),('RUNNING',7))

    def test_ten_minute_constraint_drift_rolls_back_without_new_approval(self):
        from current_test_finite_custody import FourthTenMinuteCustody
        closer,args=self.third_expired_fixture();closer.close_expired_unused_once(**args)
        with acl.owner() as con:
            con.execute('ALTER TABLE public.nexus_family_pilot_window DROP CONSTRAINT finite_duration_only')
            con.execute("ALTER TABLE public.nexus_family_pilot_window ADD CONSTRAINT finite_duration_only CHECK(duration_seconds IN (300,7200) AND closes_at=opens_at+duration_seconds*interval '1 second' AND duration_seconds>0)")
        job=FourthTenMinuteCustody(connect=acl.owner,cipher=self.case.cipher,index=self.case.index,fields=self.case.fields,target=TARGET,digest_key=KEY,run_id='fixture-fourth-run-0004',deployment_ref='a'*40,owner=acl.OWNER,previous_run_id=closer.run_id,previous_deployment_ref='f'*40,retained_runs=args['retained_runs'])
        with self.assertRaisesRegex(PermissionError,'Exact unmigrated'):self.prepare(job)
        with acl.owner() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM '+APPROVAL).fetchone(),(3,))
            self.assertEqual(con.execute('SELECT state,generation FROM nexus_pilot_refresh_v1.fences').fetchone(),('CLOSED',6))


def run():
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Custody))
    print('CURRENT_TEST_FINITE_CUSTODY_FIXTURE '+json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),provider_called=False,connected_execution=False)))
    return 0 if result.wasSuccessful() else 1
