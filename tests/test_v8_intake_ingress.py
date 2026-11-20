"""Exact inbox routing before and after a fresh intake promotion; no I/O."""
from copy import deepcopy
import json
import unittest

from scripts.v8_session_wsgi import V8SessionIngress
from tests.test_v8_session_wsgi import BINDING, NOW, SECRET, KEY, FakeStore, packet, sign


class IntakeStore(FakeStore):
    def __init__(self, timeline):
        super().__init__(timeline)
        self.document['intake_id'] = self.document.pop('session_id')
        self.route = None
        self.lookups = []

    def receipt_route(self, provider_id, **scope):
        self.lookups.append((provider_id, scope))
        return deepcopy(self.route)


class FreshIngressTests(unittest.TestCase):
    def setUp(self):
        self.timeline = []
        self.session = FakeStore(self.timeline)
        self.original = deepcopy(self.session.document)
        self.session.document = None
        self.intake = IntakeStore(self.timeline)
        self.ingress = V8SessionIngress(store=self.session, intake_store=self.intake,
            binding=BINDING, app_secret=SECRET, digest_key=KEY, clock=lambda: NOW)

    def receive(self, value=None, signature=None):
        raw = json.dumps(packet() if value is None else value, indent=2).encode()
        return self.ingress.receive(raw, sign(raw) if signature is None else signature)

    def test_new_user_packet_goes_only_to_prepared_intake(self):
        self.assertEqual(self.receive(), 'ENQUEUED')
        self.assertEqual(len(self.intake.queued), 1)
        self.assertEqual(self.session.queued, [])
        raw = self.intake.queued[0][1]['raw']
        self.assertEqual(sign(raw), self.intake.queued[0][1]['signature'])

    def test_promoted_session_becomes_route_without_copying_intake_inbox(self):
        self.receive()
        self.session.document = deepcopy(self.original)
        self.assertEqual(self.receive(), 'ENQUEUED')
        self.assertEqual(len(self.intake.queued), 1)
        self.assertEqual(len(self.session.queued), 1)

    def test_signature_is_checked_before_any_private_read(self):
        with self.assertRaises(PermissionError):
            self.receive(signature='sha256=' + '0' * 64)
        self.assertEqual(self.timeline, [])
        self.assertEqual(self.intake.lookups, [])

    def test_old_delivery_receipt_remains_with_original_booked_session(self):
        old = 'v8s-original-booked-20261119'
        self.session.document = dict(self.original, session_id=old)
        self.intake.route = {'kind': 'SESSION', 'id': old}
        self.assertEqual(self.receive(packet(status='delivered')), 'ENQUEUED')
        self.assertEqual(self.session.queued[0][0], old)
        self.assertEqual(self.intake.queued, [])

    def test_intake_delivery_callback_stays_with_its_receipt_after_promotion(self):
        self.session.document = deepcopy(self.original)
        self.intake.route = {'kind': 'INTAKE', 'id': BINDING['session_id']}
        self.assertEqual(self.receive(packet(status='read')), 'ENQUEUED')
        self.assertEqual(len(self.intake.queued), 1)
        self.assertEqual(self.session.queued, [])

    def test_callback_racing_post_receipt_is_not_falsely_acknowledged(self):
        self.assertEqual(self.receive(packet(status='delivered')), 'NOT_COMMITTED')
        self.assertEqual(self.intake.queued + self.session.queued, [])

    def test_mismatched_intake_binding_is_denied(self):
        for field, value in (('self_review_approved', False), ('phone_id', '99999999999'),
                             ('calendar_id', 'another-calendar'), ('sender_digest', '0' * 64)):
            original = deepcopy(self.intake.document)
            self.intake.document[field] = value
            with self.subTest(field=field):
                self.assertEqual(self.receive(), 'DENIED')
            self.intake.document = original
        self.assertEqual(self.intake.queued, [])

    def test_without_explicit_fresh_store_missing_session_is_still_denied(self):
        self.ingress = V8SessionIngress(store=self.session, binding=BINDING,
            app_secret=SECRET, digest_key=KEY, clock=lambda: NOW)
        self.assertEqual(self.receive(), 'DENIED')
        self.assertEqual(self.intake.queued, [])


if __name__ == '__main__':
    unittest.main()
