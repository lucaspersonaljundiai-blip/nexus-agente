"""Signed repeat routing: preserve old booking and deduplicate forwarded input."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import unittest

from scripts.v8_repeat_intake import RepeatRouter, repeat_identity, new_request_text
from scripts.v8_session_protocol import inspect_incoming, sender_digest

NOW = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
SECRET, KEY = b's' * 32, b'k' * 32
ANCHOR = 'v8s-test-anchor'
PHONE, SENDER = '1368227223044885', '5511995814886'
BINDING = dict(clinic_id='clinic-test', calendar_id='test@group.calendar.google.com',
               patient_sender=SENDER, professional_sender=SENDER, phone_id=PHONE,
               professional_id='professional-test', unit_id='unit-test',
               sender_digest=sender_digest(digest_key=KEY, clinic_id='clinic-test', sender=SENDER))


def packet(text, n, context=None):
    message = {'id': 'wamid.repeat' + str(n), 'from': SENDER,
               'timestamp': str(int(NOW.timestamp())), 'type': 'text', 'text': {'body': text}}
    if context is not None:
        message['context'] = {'id': context}
    raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [
        {'field': 'messages', 'value': {'messaging_product': 'whatsapp',
         'metadata': {'phone_number_id': PHONE}, 'messages': [message]}}]}]}).encode()
    signature = 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
    event = inspect_incoming(raw, signature, app_secret=SECRET, digest_key=KEY,
        clinic_id=BINDING['clinic_id'], phone_id=PHONE, sender=SENDER, now=NOW)
    return dict(raw=raw, signature=signature, event_digest=event['event_digest'])


class Inbox:
    def __init__(self):
        self.rows, self.snapshots = {}, {}

    def snapshot(self, identity):
        return deepcopy(self.snapshots.get(identity))

    def enqueue_raw(self, identity, *, raw, signature, event_digest):
        key = (identity, event_digest)
        if key in self.rows:
            return {'status': 'ALREADY_ENQUEUED'}
        self.rows[key] = (raw, signature)
        return {'status': 'ENQUEUED'}


class Intake(Inbox):
    def __init__(self):
        super().__init__()
        self.latest, self.prepared, self.routes = None, 0, {}

    def latest_repeat(self, anchor, *, binding):
        return self.snapshot(self.latest)

    def prepare_repeat_once(self, anchor, row, *, binding, app_secret, digest_key, now):
        identity, ref = repeat_identity(anchor, binding, row['event_digest'])
        if identity not in self.snapshots:
            self.prepared += 1
            self.snapshots[identity] = dict(intake_id=identity, request_ref=ref,
                expires_at=(now + timedelta(hours=24)).isoformat())
        self.latest = identity
        return dict(status='PREPARED', intake=self.snapshot(identity))

    def receipt_route(self, provider_id, **kwargs):
        return self.routes.get(provider_id)


class RepeatIntakeTests(unittest.TestCase):
    def setUp(self):
        self.store, self.intakes = Inbox(), Intake()
        self.anchor = dict(session_id=ANCHOR, phase='BOOKED', state={'booking': {'event_id': 'old-event'}})
        self.router = RepeatRouter(anchor=ANCHOR, binding=BINDING,
            store=self.store, intake_store=self.intakes, app_secret=SECRET, digest_key=KEY,
            clock=lambda: NOW, authority=lambda: True)

    def test_two_new_intakes_and_crash_replay_preserve_old_booking(self):
        before = deepcopy(self.anchor)
        first = packet('Olá, gostaria de marcar uma nova consulta.', 1)
        target = self.router.forward(self.anchor, first)
        self.assertIsNotNone(target)
        self.assertEqual(target, self.router.forward(self.anchor, first))
        self.assertEqual(self.intakes.prepared, 1)
        self.assertEqual(len(self.intakes.rows), 1)
        followup = packet('Quero fazer uma avaliação', 2)
        self.assertEqual(self.router.forward(self.anchor, followup), target)
        self.store.snapshots[target] = {'phase': 'BOOKED'}
        next_target = self.router.forward(self.anchor, packet('Quero agendar outra consulta', 3))
        self.assertNotEqual(next_target, target)
        self.assertEqual(self.intakes.prepared, 2)
        self.assertEqual(self.anchor, before)

    def test_no_new_intake_for_greetings_status_cancel_negation_or_untrusted_input(self):
        for i, phrase in enumerate(('Oi', 'Teste', 'status', 'Quero cancelar uma consulta',
                 'Não quero marcar uma consulta', 'Quero remarcar uma consulta')):
            self.assertIsNone(self.router.forward(self.anchor, packet(phrase, i)))
        row = packet('Quero marcar consulta', 10)
        row['signature'] = 'sha256=' + '0' * 64
        self.assertIsNone(self.router.forward(self.anchor, row))
        self.assertEqual(self.intakes.prepared, 0)

    def test_hold_or_old_prompt_does_not_route_to_new_identity(self):
        row = packet('Quero marcar consulta', 1)
        self.assertIsNone(self.router.forward(dict(self.anchor, phase='HOLD'), row))
        target = self.router.forward(self.anchor, row)
        self.intakes.routes['wamid.old'] = {'kind': 'SESSION', 'id': ANCHOR}
        self.assertIsNone(self.router.forward(self.anchor, packet('Quero cancelar', 2, 'wamid.old')))
        self.assertEqual(self.intakes.prepared, 1)
        self.assertEqual(self.intakes.latest, target)

    def test_promoted_intake_gets_session_inbox_without_new_booking(self):
        target = self.router.forward(self.anchor, packet('Quero marcar consulta', 1))
        self.store.snapshots[target] = {'phase': 'OFFERED'}
        row = packet('Oi', 2)
        self.assertEqual(self.router.forward(self.anchor, row), target)
        self.assertIn((target, row['event_digest']), self.store.rows)
        self.assertEqual(self.intakes.prepared, 1)


if __name__ == '__main__':
    unittest.main()
