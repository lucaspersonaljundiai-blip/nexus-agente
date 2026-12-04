"""End-to-end, multi-patient: signed WhatsApp -> receiver -> intake -> offer -> two taps -> booking.

Real stores on a disposable local Postgres with the V8 schema (NEXUS_TEST_PG_DSN), real signed
envelopes, the real receiver, real intake/session coordinators and the real booking-evidence check.
Faked: the Meta send and the Google Calendar provider (no network). Fictitious numbers only.
"""
import hashlib
import hmac
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from scripts.v8_intake_store import CALENDAR, CLINIC, V8IntakeStore
from scripts.v8_intake_worker import FreshIntakeCoordinator
from scripts.v8_multi_ingress import V8MultiIngress
from scripts.v8_multi_worker import MultiWorker, list_attendances
from scripts.v8_session_evidence import verify_booking_evidence
from scripts.v8_session_protocol import sender_digest
from scripts.v8_session_store import V8SessionStore, _hash
from scripts.v8_session_worker import SessionCoordinator, test_candidates, utcnow
from tests.test_v8_intake_protocol import image
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent
from tests import test_v8_intake_store as fresh
from scripts.v8_booking_changes import CalendarObservation, ChangeCoordinator, ChangeOutcome, ChangePolicy, iso
from scripts.v8_booking_change_protocol import build_message, inspect_incoming as change_inspect
from scripts.v8_booking_change_store import PgBookingChangeStore
from scripts.v8_booking_origin import load_booking_origin

DSN = os.environ.get('NEXUS_TEST_PG_DSN')
SECRET, KEY, PHONE, PRO = b'a' * 32, b'd' * 32, '1368227223044885', '5511900000099'
A, B = '5511911110001', '5511911110002'


def now():
    return datetime.now(timezone.utc)


def envelope(sender, wamid, *, text=None, token=None, context=None):
    event = {'id': wamid, 'from': sender, 'timestamp': str(int(now().timestamp()))}
    if text is not None:
        event.update(type='text', text={'body': text})
    else:
        event.update(type='interactive', context={'id': context}, interactive=dict(
            type='button_reply', button_reply=dict(id=token, title='irrelevante')))
    raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [{'field': 'messages', 'value': {
        'messaging_product': 'whatsapp', 'metadata': {'phone_number_id': PHONE}, 'messages': [event]}}]}]}).encode()
    return raw, 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()


class Transport:
    def __init__(self):
        self.sent = []          # (recipient, kind)
    def send_intake_once(self, payload, *, snapshot, digest_key, presentation):
        self.sent.append((snapshot['patient_sender'], 'intake'))
        return SimpleNamespace(state='ACCEPTED', provider_id='wamid.i%d' % len(self.sent))
    def send_session_once(self, payload, *, session, kind, digest_key, presentation=None):
        self.sent.append((session['patient_sender'], kind))
        return SimpleNamespace(state='ACCEPTED', provider_id='wamid.s%d' % len(self.sent))


class Image:
    def resolve(self):
        return image(expires_at=now() + timedelta(days=20))


class Calendar:
    """Stands in for the Google adapter. Uses the REAL store claim protocol and the REAL evidence check."""
    def __init__(self, store):
        self.store, self.taken, self.books = store, set(), []
    def availability(self, candidates):
        free = [c for c in candidates if c['slot_id'] not in self.taken]
        return dict(status='AVAILABLE', slots=free, checked_at=now().isoformat())
    def book(self, snap):
        slot = next(o for o in snap['state']['options'] if o['slot_id'] == snap['state']['selected_slot'])
        if slot['slot_id'] in self.taken:
            return {'status': 'CONFLICT'}
        sid, state = snap['session_id'], snap['state']
        ident = _hash([sid, snap['binding_hash'], snap['generation'], slot, state['selection_event_digest'],
                       state['confirmation_event_digest'], state['professional_event_digest']])
        epoch = 'v8epoch-' + ident[:32]
        run, op = 'nia-v6-v7-epoch-' + ident[:24], 'v8book-' + ident[:32]
        opened = now()
        cfg = dict(run_id=run, operation_ref=op, session_binding_hash=snap['binding_hash'], selected_slot=slot,
                   legacy_config=dict(run_id=run, offer_ref=epoch, recipient=snap['patient_sender'],
                       service_id='solo-test', slot_id=slot['slot_id'], start=slot['start'], end=slot['end'],
                       opens_at=opened.isoformat(), closes_at=(opened + timedelta(minutes=10)).isoformat(),
                       authority_until=(opened + timedelta(minutes=11)).isoformat(), calendar_summary='NEXUS — Testes'))
        assert self.store.claim_epoch(sid, epoch_id=epoch, purpose='BOOKING', config=cfg)['status'] == 'CLAIMED'
        claimed = self.store.claim_booking_once(sid, expected_revision=snap['revision'],
            booking_run_id=run, operation_ref=op, event_ref=_hash([epoch, 'booking_claim']))
        assert claimed['status'] == 'CLAIMED', claimed
        current = self.store.snapshot(sid)
        assert verify_booking_evidence(self.store, current, app_secret=SECRET, digest_key=KEY, now=now()) is True
        for phase in ('PROVISION_ATTEMPTED', 'PREPARED', 'START_ATTEMPTED', 'RUNNING', 'EXECUTE_ATTEMPTED'):
            assert self.store.record_epoch(sid, epoch, phase=phase,
                policy_revision=None if phase == 'PROVISION_ATTEMPTED' else 7)['status'] == 'RECORDED'
        self.taken.add(slot['slot_id']); self.books.append((snap['patient_sender'], slot['slot_id']))
        intent = WriteIntent(current['clinic_id'], current['calendar_id'], current['professional_id'],
            current['unit_id'], run + ':' + op, op, 'create',
            datetime.fromisoformat(slot['start']), datetime.fromisoformat(slot['end']))
        done = self.store.finish_booking_once(sid, outcome='CONFIRMED', provider_id=intent.event_id,
            event_ref=_hash([epoch, 'booking_verified']))
        assert done['status'] == 'RECORDED', done
        assert self.store.record_epoch(sid, epoch, phase='STOP_ATTEMPTED', policy_revision=7)['status'] == 'RECORDED'
        assert self.store.record_epoch(sid, epoch, phase='CLOSED', policy_revision=7, outcome='CONFIRMED')['status'] == 'RECORDED'
        return {'status': 'CONFIRMED'}


@unittest.skipUnless(DSN, 'NEXUS_TEST_PG_DSN required')
class MultiPatientEndToEnd(unittest.TestCase):
    def setUp(self):
        os.environ['NEXUS_V8_MULTI_PATIENT'] = 'YES'
        import psycopg
        self.conn = lambda: psycopg.connect(DSN)
        with psycopg.connect(DSN, autocommit=True) as c:
            c.execute('SET session_replication_role = replica')
            c.execute('TRUNCATE nexus_v7_test.v8_intake_states, nexus_v7_test.v8_session_sessions CASCADE')
        auth = lambda: True
        self.sess = V8SessionStore(self.conn, current_authority=auth, enabled=True)
        self.intake = V8IntakeStore(self.conn, current_authority=auth, enabled=True)
        base = dict(clinic_id=CLINIC, calendar_id=CALENDAR, professional_id='prof-1', unit_id='unit-1',
                    professional_sender=PRO, phone_id=PHONE)
        self.ing = V8MultiIngress(store=self.sess, intake_store=self.intake, base_binding=base,
                                  app_secret=SECRET, digest_key=KEY, open_new=True)
        self.transport, self.calendar, self.image = Transport(), Calendar(self.sess), Image()
        self.n = 0

        def factory(item):
            snap = (self.sess if item['kind'] == 'SESSION' else self.intake).snapshot(item['id'])
            b = dict(session_id=item['id'], clinic_id=snap['clinic_id'], calendar_id=snap['calendar_id'],
                     sender=snap['patient_sender'], professional_sender=snap['professional_sender'],
                     phone_id=PHONE)
            co = SessionCoordinator(store=self.sess, session_id=item['id'], binding=b, app_secret=SECRET,
                digest_key=KEY, transport=self.transport, calendar=self.calendar, image_authority=self.image)
            if item['kind'] == 'SESSION':
                return co
            return FreshIntakeCoordinator(store=self.intake, intake_id=item['id'], binding=b, app_secret=SECRET,
                digest_key=KEY, transport=self.transport, session_coordinator=co, image_authority=self.image)
        self.mw = MultiWorker(lister=lambda: list_attendances(self.sess), factory=factory, clock=utcnow)

    def tearDown(self):
        os.environ.pop('NEXUS_V8_MULTI_PATIENT', None)

    # ---- helpers
    def say(self, sender, text):
        self.n += 1
        self.assertEqual(self.ing.receive(*envelope(sender, 'wamid.in%d' % self.n, text=text)), 'ENQUEUED')

    def last_prompt(self, sender):
        d = sender_digest(digest_key=KEY, clinic_id=CLINIC, sender=sender)
        sid = self.sess.latest_for_sender(clinic_id=CLINIC, sender_digest=d, calendar_id=CALENDAR)
        if sid is not None:
            msgs = self.sess.list_messages(sid, with_presentation=True)
        else:
            iid = self.intake.latest_for_sender(clinic_id=CLINIC, sender_digest=d, calendar_id=CALENDAR)
            msgs = self.intake.list_messages(iid, with_presentation=True)
        accepted = [m for m in msgs if m['state'] == 'ACCEPTED' and m['actions']]
        return accepted[-1]

    def tap(self, sender, choice=None, action=None):
        prompt = self.last_prompt(sender)
        act = next(a for a in prompt['actions']
                   if (a['choice'] == choice if action is None else (a['action'] == action and (choice is None or a['choice'] == choice))))
        self.n += 1
        self.assertEqual(self.ing.receive(*envelope(sender, 'wamid.in%d' % self.n, token=act['token'],
                                                    context=prompt['provider_id'])), 'ENQUEUED')

    def run_ticks(self, k=4):
        for _ in range(k):
            r = self.mw.tick()
            self.assertNotEqual(r, 'HOLD_PRIVATE_REVIEW', self.mw.halted)

    def phase(self, sender):
        d = sender_digest(digest_key=KEY, clinic_id=CLINIC, sender=sender)
        sid = self.sess.latest_for_sender(clinic_id=CLINIC, sender_digest=d, calendar_id=CALENDAR)
        return None if sid is None else self.sess.snapshot(sid)['phase']

    def book_one(self, sender):
        self.say(sender, 'agendar'); self.run_ticks()
        for choice in ('1', 'CONFIRM', '1', 'CONFIRM', '1', 'CONFIRM', '1', 'CONFIRM', 'CONFIRM'):
            self.tap(sender, choice=choice); self.run_ticks()
        self.assertEqual(self.phase(sender), 'OFFERED')
        self.tap(sender, action='SELECT'); self.run_ticks()
        self.assertEqual(self.phase(sender), 'SELECTED')
        self.tap(sender, action='CONFIRM'); self.run_ticks()

    def test_two_patients_book_distinct_slots_with_two_taps_and_never_cross_talk(self):
        self.book_one(A)
        self.assertEqual(self.phase(A), 'BOOKED')
        self.book_one(B)
        self.assertEqual(self.phase(B), 'BOOKED')
        self.assertEqual(len(self.calendar.books), 2)
        self.assertEqual(len({slot for _, slot in self.calendar.books}), 2)       # no double booking
        # every message went only to its own patient; the professional number never received anything
        self.assertTrue(all(r in (A, B) for r, _ in self.transport.sent))
        self.assertNotIn(PRO, [r for r, _ in self.transport.sent])
        # no 'professional_review' prompt exists in direct mode
        self.assertNotIn('professional_review', [k for _, k in self.transport.sent])
        # exactly the two patient actions authorized the booking
        snap = self.sess.snapshot(self.sess.latest_for_sender(clinic_id=CLINIC,
            sender_digest=sender_digest(digest_key=KEY, clinic_id=CLINIC, sender=A), calendar_id=CALENDAR))
        self.assertEqual(snap['state']['booking']['status'], 'CONFIRMED')

    # ---- cancel in multi-patient mode, on a direct booking
    def test_each_patient_can_cancel_only_their_own_direct_booking(self):
        self.book_one(A); self.book_one(B)
        self.assertEqual(self.sess.pilot_identifiers(clinic_id=CLINIC, calendar_id=CALENDAR), ('prof-1', 'unit-1'))
        sess = lambda who: self.sess.latest_for_sender(clinic_id=CLINIC, calendar_id=CALENDAR,
            sender_digest=sender_digest(digest_key=KEY, clinic_id=CLINIC, sender=who))
        sa, sb = sess(A), sess(B)
        load = lambda sid: load_booking_origin(self.sess, sid, app_secret=SECRET, digest_key=KEY, now=now(), enabled=True)
        oa, ob = load(sa), load(sb)
        self.assertIsNotNone(oa); self.assertIsNotNone(ob)           # direct bookings replay from signed evidence
        self.assertEqual((oa.patient_sender, ob.patient_sender), (A, B))
        events = []
        class Cal:
            def read_current(c, origin, current):
                from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent
                w = WriteIntent(origin.clinic_id, origin.calendar_id, origin.professional_id, origin.unit_id,
                    origin.booking_id, origin.operation_ref, 'create', origin.starts_at, origin.ends_at)
                return CalendarObservation(origin.origin_sha256, origin.calendar_id, origin.event_id,
                    current.etag if current else '"v1"', current.starts_at if current else origin.starts_at,
                    current.ends_at if current else origin.ends_at, now(), True,
                    current.provider_intent_sha256 if current else w.fingerprint)
            def availability(c, origin, current): return []
            def execute_change(c, origin, intent, *, admission):
                assert admission(intent); events.append(origin.patient_sender)
                return ChangeOutcome('APPLIED', intent.event_id, operation_sha256=intent.intent_sha256, observed_at=now())
            def reconcile_change(c, origin, intent): raise AssertionError
        changes = PgBookingChangeStore(self.conn, current_authority=lambda: True, enabled=True,
            app_secret=SECRET, digest_key=KEY)
        coord = ChangeCoordinator(store=changes, origin_loader=load,
            policy=ChangePolicy(frozenset(), True, any_session=True), calendar=Cal(),
            app_secret=SECRET, digest_key=KEY, current_authority=lambda: True, enabled=True, clock=now)

        def packet(sid, who, *, text=None, token=None, context=None):
            self.n += 1
            origin = load(sid)
            if text is not None:
                import time; time.sleep(max(0, (origin.verified_at.replace(microsecond=0) + timedelta(seconds=1) - now()).total_seconds()) + 0.02)
            ev = {'id': 'wamid.chg%d' % self.n, 'from': who, 'timestamp': str(int(now().timestamp()))}
            if text is not None: ev.update(type='text', text={'body': text})
            else: ev.update(type='interactive', context={'id': context}, interactive=dict(
                type='button_reply', button_reply=dict(id=token, title='x')))
            raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [{'field': 'messages', 'value': {
                'messaging_product': 'whatsapp', 'metadata': {'phone_number_id': PHONE}, 'messages': [ev]}}]}]}).encode()
            sig = 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
            e = change_inspect(raw, sig, app_secret=SECRET, digest_key=KEY, clinic_id=origin.clinic_id,
                phone_id=PHONE, sender=who, now=now())
            self.assertEqual(self.sess.enqueue_raw(sid, raw=raw, signature=sig, event_digest=e['event_digest'])['status'], 'ENQUEUED')
            return raw, sig
        # B tries to cancel A's booking with B's own signed packet: refused, nothing opens
        raw, sig = packet(sb, B, text='cancelar')
        self.assertNotEqual(coord.receive(sa, raw, sig, change_id='chg-cross')['status'], 'OPENED')
        # A cancels hers: request -> confirm -> applied; B's booking untouched
        raw, sig = packet(sa, A, text='cancelar')
        op = coord.receive(sa, raw, sig, change_id='chg-a')
        self.assertEqual(op['status'], 'OPENED', op); op = op['operation']
        plan = build_message(op, 'cancel_review', KEY, A, presentation=fresh.presentation(now()))
        self.assertEqual(changes.plan_once(plan)['status'], 'PLANNED')
        self.assertEqual(changes.claim_message(plan)['status'], 'CLAIMED')
        self.assertEqual(changes.finish_message(plan, 'ACCEPTED', 'wamid.chgprompt1')['status'], 'ACCEPTED')
        tok = next(a for a in plan.actions if a['action'] == 'CONFIRM')['token']
        raw, sig = packet(sa, A, token=tok, context='wamid.chgprompt1')
        res = coord.receive(sa, raw, sig)
        self.assertEqual(res['status'], 'TRANSITIONED', res)
        self.assertEqual(res['operation']['phase'], 'READY')
        self.assertEqual(coord.execute_ready('chg-a'), {'status': 'APPLIED'})
        self.assertEqual(events, [A])
        self.assertFalse(changes.current_verified(oa).active)
        self.assertTrue(changes.current_verified(ob) is None or changes.current_verified(ob).active)


if __name__ == '__main__':
    unittest.main()
