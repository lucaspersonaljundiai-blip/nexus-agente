"""Receipt privacy, durable-booking gate and no-retry transport contracts."""
import json
import unittest
from datetime import datetime, timedelta, timezone

from scripts.v6_meta_test_transport import (
    V6MetaTestTransport, booking_receipt_payload,
)
from scripts.v6_pg_meta_outbox import V6PgMetaOutbox
from scripts.v6_private_receipt_phase_upgrade import main as upgrade


class Cursor:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.queries = []

    def execute(self, query, params=None):
        self.queries.append((query, params))

    def fetchone(self):
        return next(self.rows)


class BookingReceiptTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)
        self.payload = booking_receipt_payload(
            self.start, recipient='5511999999999')
        self.outbox = V6PgMetaOutbox(
            lambda: None, run_id='nia-v6-receipt-test', clinic_id='clinic',
            sender_digest='a'*64, digest_key=b'k'*32,
            private_send_authority=lambda *_: False, enabled=True)

    def transport(self, opener, enabled=True):
        return V6MetaTestTransport(
            access_token='synthetic-test-token-'+'x'*40,
            graph_version='v22.0', test_phone_number_id='123456789012345',
            allowed_recipient='5511999999999', opener=opener, enabled=enabled)

    def gate(self, offer_state='CONFIRMED', event=('event-confirmed',),
             confirmation='c'*64):
        now = datetime.now(timezone.utc)
        run = (now-timedelta(minutes=1), now+timedelta(minutes=10),
               now+timedelta(minutes=20), 'RUNNING', True, True, True, now)
        offer = (offer_state, now+timedelta(minutes=5),
                 'slot-1', 'b'*64, confirmation)
        cur = Cursor([run, offer, event])
        permitted = self.outbox._run_and_offer(
            cur, offer_ref='offer-1', kind='RECEIPT')
        return permitted, cur

    def test_brasilia_time_without_debug_or_provider_identifiers(self):
        self.assertEqual(self.payload['text']['body'],
            'Agendamento confirmado para 17/11/2026 às 09:00 '
            '(horário de Brasília).')
        with self.assertRaises(PermissionError):
            booking_receipt_payload(self.start.replace(tzinfo=None),
                                    recipient='5511999999999')

    def test_both_clicks_and_persisted_confirmed_event_required(self):
        self.assertTrue(self.gate()[0])
        self.assertFalse(self.gate(offer_state='SELECTED')[0])
        self.assertFalse(self.gate(event=None)[0])
        self.assertFalse(self.gate(event=(None,))[0])
        self.assertFalse(self.gate(confirmation='b'*64)[0])
        self.assertFalse(self.gate(confirmation=None)[0])

    def test_receipt_lookup_is_bound_to_exact_operation_and_calendar(self):
        permitted, cur = self.gate()
        self.assertTrue(permitted)
        query, values = cur.queries[-1]
        self.assertIn("b.state='CONFIRMED'", query)
        self.assertIn('b.calendar_id=r.calendar_id', query)
        self.assertIn('FOR SHARE OF b', query)
        self.assertEqual(values[:3], ('nia-v6-receipt-test','clinic','clinic'))
        self.assertTrue(values[3].startswith('v6-'))
        self.assertEqual(values[4], 'slot-1')

    def test_noncanonical_payload_and_wrong_recipient_never_send(self):
        def forbidden(*_, **__):
            self.fail('Unapproved Meta POST')
        transport = self.transport(forbidden)
        for payload in (
            {**self.payload, 'to': '5511888888888'},
            {**self.payload, 'extra': True},
            {**self.payload, 'text': {'body': 'Confirmed event-id'}},
        ):
            self.assertEqual(transport.send_receipt_once(payload).state,'UNKNOWN')
        self.assertEqual(self.transport(forbidden, enabled=False)
                         .send_receipt_once(self.payload).state,'UNKNOWN')
        # The old menu method still cannot be used to send final receipts.
        self.assertEqual(transport.send_once(self.payload).state,'UNKNOWN')

    def test_one_http_attempt_and_unknown_never_triggers_transport_retry(self):
        observed=[]
        def timeout(request, **kwargs):
            observed.append(json.loads(request.data))
            raise OSError('synthetic private failure')
        result=self.transport(timeout).send_receipt_once(self.payload)
        self.assertEqual(result.state,'UNKNOWN')
        self.assertEqual(observed,[self.payload])
        self.assertNotIn('private failure',repr(result))

    def test_upgrade_cannot_run_without_private_gate_and_reviewed_hash(self):
        self.assertEqual(upgrade({}),2)


if __name__ == '__main__':
    unittest.main()
