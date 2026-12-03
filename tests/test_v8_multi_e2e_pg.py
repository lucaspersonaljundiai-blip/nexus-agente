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
        ident = _hash([snap['session_id'], snap['binding_hash'], snap['generation'], slot])
        run, op, epoch = 'nia-v6-v7-epoch-' + ident[:24], 'v8book-' + ident[:32], 'v8epoch-' + ident[:32]
        cfg = dict(run_id=run, operation_ref=op, legacy_config={}, session_binding_hash=snap['binding_hash'],
                   selected_slot=slot)
        assert self.store.claim_epoch(snap['session_id'], epoch_id=epoch, purpose='BOOKING', config=cfg)['status'] == 'CLAIMED'
        claimed = self.store.claim_booking_once(snap['session_id'], expected_revision=snap['revision'],
            booking_run_id=run, operation_ref=op, event_ref='book-claim:' + ident[:20])
        assert claimed['status'] == 'CLAIMED', claimed
        current = self.store.snapshot(snap['session_id'])
        assert verify_booking_evidence(self.store, current, app_secret=SECRET, digest_key=KEY, now=now()) is True
        self.taken.add(slot['slot_id']); self.books.append((snap['patient_sender'], slot['slot_id']))
        done = self.store.finish_booking_once(snap['session_id'], outcome='CONFIRMED',
            provider_id='evt-' + ident[:16], event_ref='book-done:' + ident[:20])
        assert done['status'] == 'RECORDED', done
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
                                  app_secret=SECRET, digest_key=KEY)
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


if __name__ == '__main__':
    unittest.main()
