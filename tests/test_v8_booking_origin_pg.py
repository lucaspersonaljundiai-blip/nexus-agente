"""Historical origin against disposable PostgreSQL, with native V8 ancestry.

Opt-in only; the shared connector refuses every DB except v7_disposable.
Run serially because setup truncates that disposable schema. All WhatsApp
envelopes, receipts and Calendar results are synthetic test fixtures. The
questionnaire and booking transitions use production signing, reducers and
owner APIs, with actual DB timestamps; no V7 conversation/run is fabricated.
There is no provider I/O, migration change, or operational database access.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import hmac
import json
import unittest

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent
from scripts import v8_intake_audio as audio_release
from scripts.v8_booking_origin import BookingOrigin, load_booking_origin
from scripts.v8_intake_media import MediaJournal
from scripts.v8_intake_protocol import inspect_incoming as inspect_incoming_intake
from scripts.v8_media_contract import audio_key
from scripts.v8_session_evidence import verify_booking_evidence
from scripts.v8_session_flow import action_transition, offer_transition
from scripts.v8_session_protocol import build_message, inspect_incoming
from scripts.v8_session_store import V8SessionStore, _hash
from tests import test_v8_intake_store as fresh
from tests import test_v8_intake_mode_pg as mode


SESSION = fresh.INTAKE


def _opening_audio_sent(self, current):
    key = audio_key(current, purpose='OPENING')
    return any(m['message_key'] == key for m in MediaJournal(self.store).messages(current['intake_id']))


def _deliver_opening_audio(self, current):
    journal = MediaJournal(self.store)
    stage, _ = audio_release._selection(current, 'OPENING')
    _, sha256, size = audio_release.STATIC_AUDIO_ASSETS[stage]
    descriptor = dict(version=1, stage=stage, asset_sha256=sha256, asset_size=size,
        media_id='9988776655443322', expires_at=(self.now() + timedelta(days=20)).isoformat())
    descriptor = audio_release.validate_descriptor(descriptor)
    planned = journal.plan(current, descriptor, purpose='OPENING')
    self.assertEqual(planned['status'], 'PLANNED', planned)
    key = planned['message']['message_key']
    self.assertEqual(journal.claim(current, key)['status'], 'CLAIMED')
    provider = 'wamid.origin.pg.opening-audio'
    self.assertEqual(journal.finish(current['intake_id'], key, outcome='ACCEPTED',
        provider_id=provider)['status'], 'RECORDED')
    at = self.now()
    raw = json.dumps(dict(object='whatsapp_business_account', entry=[dict(changes=[dict(
        field='messages', value=dict(messaging_product='whatsapp',
            metadata=dict(phone_number_id=fresh.PHONE), statuses=[dict(id=provider,
                recipient_id=fresh.PATIENT, timestamp=str(int(at.timestamp())),
                status='delivered')]))])])).encode()
    signature = 'sha256=' + hmac.new(fresh.SECRET, raw, hashlib.sha256).hexdigest()
    event = inspect_incoming_intake(raw, signature, app_secret=fresh.SECRET,
        digest_key=fresh.KEY, clinic_id=fresh.CLINIC, phone_id=fresh.PHONE,
        sender=fresh.PATIENT, now=at, protocol_version=2)
    self.assertEqual(self.store.enqueue_raw(current['intake_id'], raw=raw, signature=signature,
        event_digest=event['event_digest'])['status'], 'ENQUEUED')


@unittest.skipUnless(fresh.DSN, 'Disposable PostgreSQL DSN not configured')
class BookingOriginPgTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        with psycopg.connect(fresh.DSN, autocommit=True) as conn:
            if conn.execute('SELECT current_database()').fetchone() != ('v7_disposable',):
                raise RuntimeError('Refusing non-disposable database')
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname='nexus_v6_runtime'").fetchone():
                raise RuntimeError('Disposable runtime role must already exist')
            for filename in ('v6_independent_test_schema.sql', 'v7_conversation.sql',
                    'v8_solo_audio_delivery.sql', 'v8_solo_medical_approval.sql',
                    'v8_resume.sql', 'v8_durable_session.sql', 'v8_fresh_intake.sql',
                    'v8_intake_mode.sql'):
                conn.execute((fresh.ROOT / 'migrations' / filename).read_text())

    connect = fresh.FreshIntakeStorePgTests.connect
    sql = fresh.FreshIntakeStorePgTests.sql
    now = fresh.FreshIntakeStorePgTests.now
    signed = fresh.FreshIntakeStorePgTests.signed
    def input(self, current, *, choice=None):
        # Protocol 2 requires the approved opening audio to be accepted and
        # delivered (signed callback) before the MODE image prompt is sent.
        # Record it through the production media journal, exactly as the
        # worker does, instead of relaxing the promotion verifier.
        if current['state']['stage'] == 'MODE' and not _opening_audio_sent(self, current):
            _deliver_opening_audio(self, current)
        return fresh.FreshIntakeStorePgTests.input(self, current, choice=choice)


    prepare = mode.FreshIntakeModePgTests.prepare
    complete = mode.FreshIntakeModePgTests.complete
    verify_complete = fresh.FreshIntakeStorePgTests.verify_complete

    def setUp(self):
        fresh.FreshIntakeStorePgTests.setUp(self)
        self.session_store = V8SessionStore(self.connect,
            current_authority=lambda: True, enabled=True)

    def deliver(self, snapshot, kind):
        plan = build_message(snapshot, kind, fresh.KEY, fresh.PATIENT)
        result = self.session_store.plan_message(SESSION,
            expected_revision=snapshot['revision'], **plan)
        self.assertEqual(result['status'], 'PLANNED', result)
        self.assertEqual(self.session_store.claim_message(SESSION,
            plan['message_key'])['status'], 'CLAIMED')
        provider = 'wamid.origin.pg.' + kind
        self.assertEqual(self.session_store.record_send(SESSION, plan['message_key'],
            outcome='ACCEPTED', provider_id=provider)['status'], 'RECORDED')
        return plan, provider

    def action(self, snapshot, kind, action, role):
        plan, provider = self.deliver(snapshot, kind)
        choice = next(item for item in plan['actions'] if item['action'] == action)
        at = self.now()
        message = dict(id='wamid.origin.pg.input.' + action, type='interactive',
            timestamp=str(int(at.timestamp())), context={'id': provider},
            interactive={'type': 'button_reply', 'button_reply': {
                'id': choice['token'], 'title': 'Synthetic disposable input'}},
            **{'from': fresh.PATIENT})
        raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [{
            'field': 'messages', 'value': {'messaging_product': 'whatsapp',
                'metadata': {'phone_number_id': fresh.PHONE}, 'messages': [message]}}]}]}).encode()
        signature = 'sha256=' + hmac.new(fresh.SECRET, raw, hashlib.sha256).hexdigest()
        parsed = inspect_incoming(raw, signature, app_secret=fresh.SECRET,
            digest_key=fresh.KEY, clinic_id=snapshot['clinic_id'], phone_id=fresh.PHONE,
            sender=fresh.PATIENT, now=at)
        digest = parsed['event_digest']
        self.assertEqual(self.session_store.enqueue_raw(SESSION, raw=raw,
            signature=signature, event_digest=digest)['status'], 'ENQUEUED')
        transition = action_transition(snapshot, role=role, action=action, event_digest=digest,
            choice=choice['choice'], occurred_at=datetime.fromtimestamp(int(message['timestamp']), at.tzinfo),
            now=at)
        result = self.session_store.commit_transition(SESSION,
            expected_revision=snapshot['revision'], **transition, event_ref='input:' + digest,
            event_kind='ACTION_' + action, inbox_event_digest=digest)
        self.assertEqual(result['status'], 'COMMITTED', result)
        return result['session']

    def book(self, *, close=True, notify=True, uncertain=False):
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

    def close_epoch(self, outcome='CONFIRMED'):
        result = self.session_store.record_epoch(SESSION, self.epoch_id,
            phase='CLOSED', policy_revision=7, outcome=outcome)
        self.assertEqual(result['status'], 'RECORDED', result)

    def load(self, store=None, **overrides):
        args = dict(app_secret=fresh.SECRET, digest_key=fresh.KEY,
            now=self.now() + timedelta(days=4), enabled=True)
        args.update(overrides)
        return load_booking_origin(store or self.session_store, SESSION, **args)

    def snapshot_tables(self):
        result = {}
        for table in ('v8_session_sessions', 'v8_session_booking_claims', 'v8_session_epochs',
                      'v8_session_events', 'v8_session_inbox', 'v8_session_outbox'):
            result[table] = self.sql('SELECT row_to_json(t)::text FROM nexus_v7_test.'
                + table + ' t WHERE session_id=%s ORDER BY row_to_json(t)::text', (SESSION,))
        return result

    def test_native_signed_booking_loads_after_expiry_without_any_write_or_legacy_ancestry(self):
        self.book()
        before = self.snapshot_tables()
        origin = self.load()
        self.assertIsInstance(origin, BookingOrigin)
        self.assertEqual(origin.booking_id, self.run_id + ':' + self.operation_ref)
        self.assertEqual(origin.booked_revision, self.booked['revision'])
        self.assertEqual(self.snapshot_tables(), before)
        self.assertEqual(self.sql('SELECT origin_kind,fresh_intake_id,source_run_id,carried_run_id,'
            'source_revision,source_state_sha256,carried_state_sha256 '
            'FROM nexus_v7_test.v8_session_sessions WHERE session_id=%s', (SESSION,)),
            [('FRESH_INTAKE', SESSION, None, None, None, None, None)])
        for table in ('nexus_v6_test.runs', 'nexus_v7_test.conversations', 'nexus_v7_test.intake_resumptions'):
            self.assertEqual(self.sql('SELECT count(*) FROM ' + table), [(0,)])
        repeated = self.session_store.claim_booking_once(SESSION,
            expected_revision=self.approved['revision'], booking_run_id=self.run_id,
            operation_ref=self.operation_ref, event_ref='must-not-reopen-create')
        self.assertEqual(repeated['status'], 'ALREADY_CLAIMED')
        self.assertEqual(self.snapshot_tables(), before)

    def test_runtime_cannot_read_private_origin_and_disabled_loader_never_connects(self):
        self.book()
        runtime = V8SessionStore(lambda: self.connect(True), current_authority=lambda: True, enabled=True)
        before = self.snapshot_tables()
        self.assertIsNone(self.load(runtime))
        disabled = V8SessionStore(lambda: self.fail('Disabled loader must not open PostgreSQL'),
            current_authority=lambda: True, enabled=True)
        self.assertIsNone(self.load(disabled, enabled=False))
        self.assertEqual(self.snapshot_tables(), before)

    def test_readonly_repeatable_read_survives_concurrent_legitimate_status_revision(self):
        self.book()
        expected = self.load()
        self.assertIsNotNone(expected)
        case = self

        class Store:
            @contextmanager
            def owner_transaction(self):
                with case.session_store.owner_transaction() as cur:
                    class Cursor:
                        changed = False
                        def execute(self, statement, params=()):
                            cur.execute(statement, params)
                        def fetchall(self):
                            return cur.fetchall()
                        def fetchone(self):
                            row = cur.fetchone()
                            if not self.changed:
                                self.changed = True
                                state = deepcopy(case.booked['state'])
                                state['reason'] = 'STATUS_REQUESTED'
                                changed = case.session_store.commit_transition(SESSION,
                                    expected_revision=case.booked['revision'], phase='BOOKED',
                                    generation=case.booked['generation'], state=state,
                                    event_ref='status:origin-pg', event_kind='STATUS')
                                case.assertEqual(changed['status'], 'COMMITTED', changed)
                            return row
                    cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
                    cur.execute('SHOW transaction_read_only')
                    case.assertEqual(cur.fetchone(), ('on',))
                    yield Cursor()

        # The wrapper's harmless SHOW is before the loader reasserts transaction
        # mode. No SELECT establishes its MVCC snapshot until the session read.
        self.assertEqual(self.load(Store()), expected)
        self.assertEqual(self.session_store.snapshot(SESSION)['revision'], self.booked['revision'] + 1)
        self.assertEqual(self.load(), expected)

    def test_open_or_uncertain_epoch_never_becomes_a_completed_origin(self):
        self.book(close=False)
        self.assertIsNone(self.load())
        self.close_epoch('UNKNOWN')
        self.assertIsNone(self.load())

    def test_patient_notice_requires_its_own_accepted_receipt(self):
        self.book(notify=False)
        self.assertIsNone(self.load())
        self.deliver(self.booked, 'confirmed')
        self.assertIsNotNone(self.load())

    def test_mutated_claim_fails_against_immutable_journal_and_inbox(self):
        self.book()
        self.assertIsNotNone(self.load())
        for statement in (
            "UPDATE nexus_v7_test.v8_session_events SET data_json='{}'::jsonb WHERE session_id=%s",
            'DELETE FROM nexus_v7_test.v8_session_inbox WHERE session_id=%s',
        ):
            with self.subTest(statement=statement), self.assertRaises(self.psycopg.Error):
                self.sql(statement, (SESSION,))
        self.sql('UPDATE nexus_v7_test.v8_session_booking_claims SET approval_sha256=%s WHERE session_id=%s',
            ('e' * 64, SESSION))
        self.assertIsNone(self.load())


    def _reconcile_fixture(self, snapshot, found):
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
            return candidate.reconcile(value),200 if found else 404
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


if __name__ == '__main__':
    unittest.main()
