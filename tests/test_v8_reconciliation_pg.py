"""Phase 3 integration tests; separate from the frozen native gate."""
from copy import deepcopy
from datetime import timedelta
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent
from scripts.v8_session_evidence import verify_booking_evidence
from scripts.v8_session_flow import offer_transition
from scripts.v8_session_store import _hash
from tests import test_v8_booking_origin_pg as base
from tests.test_v8_booking_origin_pg import SESSION
from tests import test_v8_intake_store as fresh


class ReconciliationPgTests(base.BookingOriginPgTests):
    def book(self, *, close=True, notify=True, uncertain=False, interrupted=False):
        complete = self.complete('TEXT')
        promoted = self.store.promote_once(SESSION, verify=self.verify_complete)
        self.assertEqual(promoted['status'], 'PROMOTED', promoted)
        current = promoted['session']
        self.assertEqual(current['answers'], complete['state']['answers'])
        at = self.now()
        start = (at + timedelta(hours=2)).replace(second=0, microsecond=0)
        end = start + timedelta(minutes=30)
        slot = dict(slot_id='origin-pg-slot', start=start.isoformat(), end=end.isoformat())
        transition = offer_transition(current, [slot], checked_at=at, now=at)
        offered = self.session_store.commit_transition(SESSION, expected_revision=current['revision'],
            **transition, event_ref='offer:origin-pg', event_kind='OFFERED')
        self.assertEqual(offered['status'], 'COMMITTED', offered)
        current = offered['session']
        for args in (('offer', 'SELECT', 'PATIENT'), ('patient_review', 'CONFIRM', 'PATIENT'),
                     ('professional_review', 'APPROVE', 'PROFESSIONAL_TEST')):
            current = self.action(current, *args)
        self.approved = deepcopy(current)
        self.assertTrue(verify_booking_evidence(self.session_store, current,
            app_secret=fresh.SECRET, digest_key=fresh.KEY, now=self.now()))
        state = current['state']
        identity = _hash([SESSION, current['binding_hash'], current['generation'], slot,
            state['selection_event_digest'], state['confirmation_event_digest'],
            state['professional_event_digest']])
        self.epoch_id = 'v8epoch-' + identity[:32]
        self.run_id, self.operation_ref = 'nia-v6-v7-epoch-' + identity[:24], 'v8book-' + identity[:32]
        opened = self.now()
        config = dict(run_id=self.run_id, operation_ref=self.operation_ref,
            session_binding_hash=current['binding_hash'], selected_slot=slot,
            legacy_config=dict(run_id=self.run_id, offer_ref=self.epoch_id, recipient=fresh.PATIENT,
                service_id='solo-test', slot_id=slot['slot_id'], start=slot['start'], end=slot['end'],
                opens_at=opened.isoformat(), closes_at=(opened + timedelta(minutes=10)).isoformat(),
                authority_until=(opened + timedelta(minutes=11)).isoformat(), calendar_summary='NEXUS — Testes'))
        config['google_event_id'] = WriteIntent(current['clinic_id'], current['calendar_id'], current['professional_id'],
            current['unit_id'], self.run_id + ':' + self.operation_ref, self.operation_ref, 'create', start, end).event_id
        claimed = self.session_store.claim_epoch(SESSION,
            epoch_id=self.epoch_id, purpose='BOOKING', config=config)
        self.assertEqual(claimed['status'], 'CLAIMED', claimed)
        claimed = self.session_store.claim_booking_once(SESSION,
            expected_revision=current['revision'], booking_run_id=self.run_id,
            operation_ref=self.operation_ref, event_ref=_hash([self.epoch_id, 'booking_claim']))
        self.assertEqual(claimed['status'], 'CLAIMED', claimed)
        for phase in ('PROVISION_ATTEMPTED', 'PREPARED', 'START_ATTEMPTED', 'RUNNING', 'EXECUTE_ATTEMPTED'):
            result = self.session_store.record_epoch(SESSION, self.epoch_id, phase=phase,
                policy_revision=None if phase == 'PROVISION_ATTEMPTED' else 7)
            self.assertEqual(result['status'], 'RECORDED', result)
        intent = WriteIntent(current['clinic_id'], current['calendar_id'], current['professional_id'],
            current['unit_id'], self.run_id + ':' + self.operation_ref, self.operation_ref,
            'create', start, end)
        if interrupted:
            self.sql("INSERT INTO nexus_v6_test.runs(run_id,clinic_id,calendar_id,opens_at,closes_at,authority_until,"
                     "fence_state,relay_enabled,consent_current,calendar_exclusive) VALUES(%s,%s,%s,%s,%s,%s,'HOLD',false,true,true)",
                     (self.run_id,current['clinic_id'],current['calendar_id'],opened,
                      opened+timedelta(minutes=10),opened+timedelta(minutes=11)))
            self.sql("INSERT INTO nexus_v6_test.bookings(run_id,clinic_id,calendar_id,operation_ref,slot_id,state,event_id) "
                     "VALUES(%s,%s,%s,%s,%s,'CONFIRMED',%s)",
                     (self.run_id,current['clinic_id'],current['calendar_id'],self.operation_ref,slot['slot_id'],intent.event_id))
            self.intent=intent
            return self.session_store.snapshot(SESSION)
        if uncertain:
            held=self.session_store.finish_booking_once(SESSION,outcome='PENDING_RECONCILIATION',
                event_ref=_hash([self.epoch_id,'booking_unknown']))
            self.assertEqual(held['status'],'RECORDED',held)
            for phase,outcome in (('STOP_ATTEMPTED',None),('HOLD','PENDING_RECONCILIATION')):
                self.assertEqual(self.session_store.record_epoch(SESSION,self.epoch_id,phase=phase,
                    policy_revision=7,outcome=outcome)['status'],'RECORDED')
            self.sql("INSERT INTO nexus_v6_test.runs (run_id,clinic_id,calendar_id,opens_at,closes_at,"
                     "authority_until,fence_state,relay_enabled,consent_current,calendar_exclusive) "
                     "VALUES(%s,%s,%s,%s,%s,%s,'HOLD',false,true,true)",
                     (self.run_id,current['clinic_id'],current['calendar_id'],opened,
                      opened+timedelta(minutes=10),opened+timedelta(minutes=11)))
            self.sql("INSERT INTO nexus_v6_test.bookings (run_id,clinic_id,calendar_id,operation_ref,slot_id,"
                     "state,write_attempted_at) VALUES(%s,%s,%s,%s,%s,'WRITE_ATTEMPTED',clock_timestamp())",
                     (self.run_id,current['clinic_id'],current['calendar_id'],self.operation_ref,slot['slot_id']))
            self.intent=intent
            return self.session_store.snapshot(SESSION)
        booked = self.session_store.finish_booking_once(SESSION, outcome='CONFIRMED',
            provider_id=intent.event_id, event_ref=_hash([self.epoch_id, 'booking_verified']))
        self.assertEqual(booked['status'], 'RECORDED', booked)
        self.booked = booked['session']
        self.assertEqual(self.session_store.record_epoch(SESSION, self.epoch_id,
            phase='STOP_ATTEMPTED', policy_revision=7)['status'], 'RECORDED')
        if close:
            self.close_epoch()
        if notify:
            self.deliver(self.booked, 'confirmed')
        return self.booked

    def _reconcile_fixture(self, snapshot, found, probe=None):
        from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
            CalendarWriteCandidate,TestCalendarGrant,HttpResponse)
        from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
        from scripts.v8_native_calendar_transport import NativeCalendarLock
        from scripts.v8_calendar_reconcile import reconcile_booking
        from types import SimpleNamespace
        intent=self.intent
        calls=[]
        grant=TestCalendarGrant(intent.clinic_id,intent.calendar_id,intent.professional_id,intent.unit_id,
                                self.now()+timedelta(hours=1),'synthetic-token-'+'x'*32,WRITE_SCOPES,True)
        remote=dict(id=intent.event_id,etag='"synthetic"',status='confirmed',summary='NEXUS - TESTE FICTICIO',
                    transparency='opaque',start={'dateTime':intent.start.isoformat()},
                    end={'dateTime':intent.end.isoformat()},
                    extendedProperties={'private':{'nexusOwner':intent.owner,'nexusIntent':intent.fingerprint}})
        def transport(request):
            calls.append(request.method)
            self.assertEqual(request.method,'GET')
            return HttpResponse(200,remote) if found else HttpResponse(404)
        def readback(value):
            candidate=CalendarWriteCandidate(grant,transport=transport,clock=self.now,prewrite_check=lambda _:False)
            return candidate.reconcile(value),200 if found else 404,probe
        def stop(config,revision):
            self.assertEqual(config['run_id'],self.run_id)
            self.assertEqual(revision,7)
            self.assertEqual(self.sql('SELECT state,event_id FROM nexus_v6_test.bookings WHERE run_id=%s',
                                      (self.run_id,)),[('CONFIRMED',intent.event_id)])
            self.sql("UPDATE nexus_v6_test.runs SET fence_state='CLOSED',relay_enabled=false WHERE run_id=%s",
                     (self.run_id,))
            return 'V7_RUN_CLOSED_CREATE_DISABLED'
        provider=SimpleNamespace(matches=lambda _:True,owner_connect=self.connect,readback_create=readback,stop=stop)
        lock=NativeCalendarLock(self.connect,enabled=True,authority=lambda:True)
        with self.session_store.leader_lock(SESSION) as acquired:
            self.assertTrue(acquired)
            result=reconcile_booking(self.session_store,provider,snapshot,resource_lock=lock,clock=self.now)
        self.assertEqual(calls,['GET'])
        return result

    def test_phase3_reconciled_booking_preserves_native_origin_and_never_posts(self):
        held=self.book(uncertain=True)
        self.assertEqual(self._reconcile_fixture(held,True),'RECONCILED')
        current=self.session_store.snapshot(SESSION)
        self.assertEqual(current['phase'],'BOOKED')
        self.assertEqual(current['state']['booking']['event_id'],self.intent.event_id)
        self.deliver(current,'confirmed')
        self.assertIsNotNone(self.load())
        self.assertEqual(self.sql("SELECT count(*) FROM nexus_v7_test.v8_session_events WHERE event_kind='BOOKING_RECONCILED'"),
                         [(1,)])
        print('V8_RECONCILIATION_PG 200=BOOKED native_origin=verified provider_POST=0')

    def test_phase3_404_after_timeout_retains_durable_claim(self):
        held=self.book(uncertain=True)
        self.assertEqual(self._reconcile_fixture(held,False),'HOLD')
        self.assertEqual(self.session_store.snapshot(SESSION)['phase'],'HOLD')
        self.assertEqual(self.sql('SELECT state FROM nexus_v6_test.bookings WHERE run_id=%s',(self.run_id,)),
                         [('WRITE_ATTEMPTED',)])
        self.assertEqual(self.sql("SELECT data_json->>'status' FROM nexus_v7_test.v8_session_events "
                                  "WHERE event_kind='BOOKING_READBACK'"),[('ABSENT_UNCERTAIN',)])
        self.assertIsNone(self.load())
        print('V8_RECONCILIATION_PG 404=HOLD claim=preserved provider_POST=0')



    def test_readback_failure_is_journaled_before_network_and_throttled_across_restart(self):
        from types import SimpleNamespace
        from scripts.v8_calendar_reconcile import reconcile_booking
        from scripts.v8_native_calendar_transport import NativeCalendarLock
        from scripts.v8_multi_worker import list_attendances
        held=self.book(uncertain=True)
        calls=[]
        def broken(intent):
            self.assertEqual(self.sql("SELECT count(*) FROM nexus_v7_test.v8_session_events WHERE event_kind='BOOKING_READBACK_ATTEMPT'"),[(1,)])
            calls.append(intent.event_id)
            raise TimeoutError('synthetic provider unavailable')
        provider=SimpleNamespace(matches=lambda _:True,readback_create=broken)
        lock=NativeCalendarLock(self.connect,enabled=True,authority=lambda:True)
        scope=dict(clinic_id=held['clinic_id'],calendar_id=held['calendar_id'],phone_id=held['phone_id'])
        self.assertIn(dict(kind='SESSION',id=SESSION),list_attendances(self.session_store,scope=scope))
        with self.session_store.leader_lock(SESSION) as acquired:
            self.assertTrue(acquired)
            self.assertEqual(reconcile_booking(self.session_store,provider,held,resource_lock=lock,clock=self.now),'HOLD')
        # Another process has no memory of the failed call; only the database
        # journal prevents an immediate repeat.
        with self.session_store.leader_lock(SESSION) as acquired:
            self.assertTrue(acquired)
            self.assertEqual(reconcile_booking(self.session_store,provider,held,resource_lock=lock,clock=self.now),'HOLD')
        self.assertEqual(calls,[self.intent.event_id])
        self.assertEqual(self.sql("SELECT data_json->>'status' FROM nexus_v7_test.v8_session_events WHERE event_kind='BOOKING_READBACK'"),[('UNAVAILABLE',)])
        self.assertNotIn(dict(kind='SESSION',id=SESSION),list_attendances(self.session_store,scope=scope))
        print('V8_RECONCILE_CADENCE failed_get=1 durable_attempt=1 immediate_replay=0')

    def test_booked_confirmation_without_receipt_is_scheduled_after_restart(self):
        from scripts.v8_multi_worker import list_attendances
        snapshot=self.book(notify=False)
        scope=dict(clinic_id=snapshot['clinic_id'],calendar_id=snapshot['calendar_id'],phone_id=snapshot['phone_id'])
        self.assertIn(dict(kind='SESSION',id=SESSION),list_attendances(self.session_store,scope=scope))
        self.deliver(snapshot,'confirmed')
        self.assertNotIn(dict(kind='SESSION',id=SESSION),list_attendances(self.session_store,scope=scope))
        print('V8_CONFIRMATION_RESTART pending_scheduled=1 accepted_excluded=1')

    def test_404_permission_error_is_journaled_and_keeps_slot_held(self):
        held=self.book(uncertain=True)
        self.assertEqual(self._reconcile_fixture(held,False,'SYNC_AUTH_ERROR'),'HOLD')
        self.assertEqual(self.sql("SELECT data_json->>'status' FROM nexus_v7_test.v8_session_events WHERE event_kind='BOOKING_READBACK'"),[('SYNC_AUTH_ERROR',)])
        self.assertEqual(self.sql('SELECT state FROM nexus_v6_test.bookings WHERE run_id=%s',(self.run_id,)),[('WRITE_ATTEMPTED',)])
        print('V8_RECONCILIATION_ACCESS denied=held')

    def test_404_verified_calendar_access_does_not_release_ambiguous_post(self):
        held=self.book(uncertain=True)
        self.assertEqual(self._reconcile_fixture(held,False,'ACCESS_VERIFIED'),'HOLD')
        self.assertEqual(self.sql("SELECT data_json->>'status' FROM nexus_v7_test.v8_session_events WHERE event_kind='BOOKING_READBACK'"),[('ABSENT_ACCESS_VERIFIED',)])
        self.assertEqual(self.sql('SELECT state FROM nexus_v6_test.bookings WHERE run_id=%s',(self.run_id,)),[('WRITE_ATTEMPTED',)])
        print('V8_RECONCILIATION_ACCESS verified_absence=held late_create_risk=preserved')


    def test_recover_interrupted_stop_after_exact_durable_confirmation(self):
        from scripts.v8_calendar_reconcile import recover_closed_booking_epoch
        from scripts.v8_native_calendar_transport import NativeCalendarLock
        from types import SimpleNamespace
        booked=self.book(close=False,notify=False)
        epoch=self.session_store.list_epochs(SESSION)[0]
        config=epoch['config']
        legacy=config['legacy_config']
        self.sql("INSERT INTO nexus_v6_test.runs(run_id,clinic_id,calendar_id,opens_at,closes_at,authority_until,"
                 "fence_state,relay_enabled,consent_current,calendar_exclusive) VALUES(%s,%s,%s,%s,%s,%s,'HOLD',false,true,true)",
                 (self.run_id,booked['clinic_id'],booked['calendar_id'],legacy['opens_at'],legacy['closes_at'],legacy['authority_until']))
        self.sql("INSERT INTO nexus_v6_test.bookings(run_id,clinic_id,calendar_id,operation_ref,slot_id,state,event_id) "
                 "VALUES(%s,%s,%s,%s,%s,'CONFIRMED',%s)",
                 (self.run_id,booked['clinic_id'],booked['calendar_id'],self.operation_ref,
                  config['selected_slot']['slot_id'],config['google_event_id']))
        provider=SimpleNamespace(matches=lambda _:True)
        lock=NativeCalendarLock(self.connect,enabled=True,authority=lambda:True)
        def recover():
            with self.session_store.leader_lock(SESSION) as acquired:
                self.assertTrue(acquired)
                return recover_closed_booking_epoch(self.session_store,provider,self.session_store.snapshot(SESSION),resource_lock=lock)
        self.assertNotEqual(recover(),'RECOVERED')
        self.assertEqual(self.session_store.list_epochs(SESSION)[0]['phase'],'STOP_ATTEMPTED')
        self.sql("UPDATE nexus_v6_test.runs SET fence_state='CLOSED' WHERE run_id=%s",(self.run_id,))
        self.assertEqual(recover(),'RECOVERED')
        self.assertEqual(recover(),'ALREADY_CLOSED')
        self.assertEqual(self.session_store.snapshot(SESSION)['revision'],booked['revision'])
        self.assertEqual(self.session_store.list_epochs(SESSION)[0]['phase'],'CLOSED')
        self.assertEqual(self.sql("SELECT count(*) FROM nexus_v7_test.v8_session_events WHERE event_kind='EPOCH_RECORDED' AND data_json->>'phase'='CLOSED'"),[(1,)])
        self.assertEqual(self.sql("SELECT count(*) FROM nexus_v6_test.bookings WHERE run_id=%s",(self.run_id,)),[(1,)])
        print('V8_STOP_RECOVERY prior_hold=preserved closed=1 replay=0 provider_io=0')


    def _confirmation_worker(self,transport):
        from scripts.v8_session_worker import SessionCoordinator
        snap=self.session_store.snapshot(SESSION)
        binding=dict(session_id=SESSION,clinic_id=snap['clinic_id'],calendar_id=snap['calendar_id'],
                     sender=snap['patient_sender'],professional_sender=snap['professional_sender'],phone_id=snap['phone_id'])
        return SessionCoordinator(store=self.session_store,session_id=SESSION,binding=binding,
            app_secret=fresh.SECRET,digest_key=fresh.KEY,transport=transport,calendar=None,clock=self.now)

    def test_lost_notification_ack_reads_exact_committed_receipt_without_replay(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        self.book(notify=False)
        sent=[]
        def send(*args,**kwargs):
            sent.append(1)
            return SimpleNamespace(state='ACCEPTED',provider_id='wamid.synthetic.lostack')
        transport=SimpleNamespace(send_session_once=send)
        real=self.session_store.record_send
        def lost(*args,**kwargs):
            self.assertEqual(real(*args,**kwargs)['status'],'RECORDED')
            return {'status':'COMMIT_UNKNOWN_NO_RETRY'}
        with patch.object(self.session_store,'record_send',side_effect=lost):
            worker=self._confirmation_worker(transport)
            with self.session_store.leader_lock(SESSION) as acquired:
                self.assertTrue(acquired)
                self.assertEqual(worker._send(worker.snapshot(),'confirmed'),'SENT')
        barrier=Barrier(8,timeout=30)
        def replay(_):
            worker=self._confirmation_worker(transport)
            barrier.wait()
            with self.session_store.leader_lock(SESSION) as acquired:
                return worker._send(worker.snapshot(),'confirmed') if acquired else 'BUSY'
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(replay,range(8)))
        self.assertIn('ALREADY_SENT',results)
        self.assertTrue(all(x in ('ALREADY_SENT','BUSY') for x in results))
        self.assertEqual(sent,[1])
        self.assertEqual(self.sql("SELECT state,provider_id FROM nexus_v7_test.v8_session_outbox WHERE message_key LIKE 'confirmed:%%'"),
                         [('ACCEPTED','wamid.synthetic.lostack')])
        print('V8_NOTIFICATION_ACK committed=verified concurrent=8 sends=1')

    def test_notification_without_durable_ack_stays_held_after_restart(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from scripts.v8_session_worker import SessionHalted
        self.book(notify=False)
        sent=[]
        def send(*args,**kwargs):
            sent.append(1)
            return SimpleNamespace(state='ACCEPTED',provider_id='wamid.synthetic.unrecorded')
        transport=SimpleNamespace(send_session_once=send)
        worker=self._confirmation_worker(transport)
        with patch.object(self.session_store,'record_send',return_value={'status':'COMMIT_UNKNOWN_NO_RETRY'}):
            with self.assertRaises(SessionHalted):
                worker._send(worker.snapshot(),'confirmed')
        worker=self._confirmation_worker(transport)
        with self.assertRaises(SessionHalted):
            worker._send(worker.snapshot(),'confirmed')
        self.assertEqual(sent,[1])
        self.assertEqual(self.sql("SELECT state,provider_id FROM nexus_v7_test.v8_session_outbox WHERE message_key LIKE 'confirmed:%%'"),[('ATTEMPTED',None)])
        print('V8_NOTIFICATION_ACK absent=held sends=1 restart_replay=0')


    def test_notification_known_receipt_retries_only_local_completion(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        self.book(notify=False)
        sent,completed=[],[]
        def send(*args,**kwargs):
            sent.append(1)
            return SimpleNamespace(state='ACCEPTED',provider_id='wamid.synthetic.localretry')
        real=self.session_store.record_send
        def finish(*args,**kwargs):
            completed.append(kwargs['provider_id'])
            if len(completed)==1:
                return {'status':'COMMIT_UNKNOWN_NO_RETRY'}
            return real(*args,**kwargs)
        worker=self._confirmation_worker(SimpleNamespace(send_session_once=send))
        with patch.object(self.session_store,'record_send',side_effect=finish):
            with self.session_store.leader_lock(SESSION) as acquired:
                self.assertTrue(acquired)
                self.assertEqual(worker._send(worker.snapshot(),'confirmed'),'SENT')
        self.assertEqual(completed,['wamid.synthetic.localretry']*2)
        self.assertEqual(sent,[1])
        self.assertEqual(worker._send(worker.snapshot(),'confirmed'),'ALREADY_SENT')
        print('V8_NOTIFICATION_ACK local_completion=2 provider_sends=1')


    def test_interrupted_legacy_confirmation_resumes_cleanup_and_readback_without_create(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from types import SimpleNamespace
        from scripts.v8_calendar_reconcile import recover_interrupted_booking
        from scripts.v8_native_calendar_transport import NativeCalendarLock
        self.book(interrupted=True)
        calls=[]
        def stop(config,revision):
            self.assertEqual(config['run_id'],self.run_id)
            self.assertEqual(revision,7)
            self.assertEqual(self.session_store.snapshot(SESSION)['state']['booking']['status'],'UNKNOWN')
            self.assertEqual(self.session_store.list_epochs(SESSION)[0]['phase'],'STOP_ATTEMPTED')
            calls.append('STOP')
            self.sql("UPDATE nexus_v6_test.runs SET fence_state='CLOSED',relay_enabled=false WHERE run_id=%s",(self.run_id,))
            return 'V7_RUN_CLOSED_CREATE_DISABLED'
        provider=SimpleNamespace(matches=lambda _:True,stop=stop)
        lock=NativeCalendarLock(self.connect,enabled=True,authority=lambda:True)
        barrier=Barrier(8,timeout=30)
        def resume(_):
            barrier.wait()
            with self.session_store.leader_lock(SESSION) as acquired:
                if not acquired:
                    return 'BUSY'
                return recover_interrupted_booking(self.session_store,provider,self.session_store.snapshot(SESSION),resource_lock=lock)
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(resume,range(8)))
        self.assertEqual(results.count('READY_READBACK'),1,results)
        self.assertTrue(all(x in ('READY_READBACK','NOT_ELIGIBLE','BUSY') for x in results),results)
        self.assertEqual(calls,['STOP'])
        held=self.session_store.snapshot(SESSION)
        self.assertEqual((held['phase'],held['state']['booking']['status']),('HOLD','UNKNOWN'))
        self.assertEqual(self._reconcile_fixture(held,True),'RECONCILED')
        booked=self.session_store.snapshot(SESSION)
        self.assertEqual(booked['phase'],'BOOKED')
        self.deliver(booked,'confirmed')
        self.assertIsNotNone(self.load())
        self.assertEqual(self.sql("SELECT count(*) FROM nexus_v6_test.bookings WHERE run_id=%s",(self.run_id,)),[(1,)])
        print('V8_INTERRUPTED_LEGACY concurrent=8 cleanup=1 create=0 historical_origin=verified')

    def test_interrupted_legacy_cleanup_refuses_active_lease_and_wrong_scope(self):
        from types import SimpleNamespace
        from scripts.v8_calendar_reconcile import recover_interrupted_booking
        from scripts.v8_native_calendar_transport import NativeCalendarLock
        self.book(interrupted=True)
        calls=[]
        provider=SimpleNamespace(matches=lambda _:True,stop=lambda *args:calls.append(1))
        lock=NativeCalendarLock(self.connect,enabled=True,authority=lambda:True)
        self.sql("INSERT INTO nexus_v6_test.leases(run_id,lease_ref,state) VALUES(%s,'synthetic-active','ACTIVE')",(self.run_id,))
        with self.session_store.leader_lock(SESSION) as acquired:
            self.assertTrue(acquired)
            snap=self.session_store.snapshot(SESSION)
            self.assertEqual(recover_interrupted_booking(self.session_store,provider,snap,resource_lock=lock),'HOLD')
            self.assertEqual(recover_interrupted_booking(self.session_store,SimpleNamespace(matches=lambda _:False,stop=provider.stop),
                snap,resource_lock=lock),'HOLD')
        self.assertEqual(calls,[])
        self.assertEqual(self.session_store.snapshot(SESSION)['phase'],'BOOKING')
        self.assertEqual(self.session_store.list_epochs(SESSION)[0]['phase'],'EXECUTE_ATTEMPTED')
        print('V8_INTERRUPTED_LEGACY active_lease=held wrong_scope=held create=0')
