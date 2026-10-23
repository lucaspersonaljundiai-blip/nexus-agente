"""Offline accepted-response/receipt composition. No Meta or PostgreSQL calls."""
import json
import unittest
from unittest.mock import patch

from nexus_adaptacao.family_pilot_reply_binding import persist_accepted_reply, ReplyBindingError
import test_morpheus_receipt_ingress as ingress


class ReplyBindingTests(unittest.TestCase):
    def setUp(self):
        self.ingress = ingress.ReceiptIngressTests()
        self.ingress.setUp()
        self.addCleanup(self.ingress.doCleanups)
        self.f = self.ingress.f

    def response(self, provider=None):
        return {'messaging_product': 'whatsapp',
            'contacts': [{'input': ingress.RECIPIENT, 'wa_id': ingress.RECIPIENT}],
            'messages': [{'id': provider or self.f.args['provider_id']}]}

    def bind(self, payload=None, **changes):
        args = dict(http_status=200,
            response_body=json.dumps(self.response() if payload is None else payload).encode(),
            clinic_id='lab', phone_id=self.f.args['phone_id'], recipient=ingress.RECIPIENT,
            event_digest=self.f.event, digest_key=self.f.args['digest_key']) | changes
        return persist_accepted_reply(self.ingress.connect, **args)

    def state(self, event=None):
        return self.f.db.execute('SELECT delivery_state FROM nexus_family_pilot_events WHERE event_digest=?',
                                 (event or self.f.event,)).fetchone()[0]

    def refs(self):
        return self.f.db.execute('SELECT COUNT(*) FROM nexus_family_reply_refs').fetchone()[0]

    def set_state(self, state):
        self.f.db.execute('UPDATE nexus_family_pilot_events SET delivery_state=?', (state,))
        self.f.db.commit()

    def test_acceptance_and_binding_commit_together_without_claiming_delivery(self):
        result = self.bind()
        self.assertTrue(result['committed'])
        self.assertTrue(result['acceptance_recorded'])
        self.assertTrue(result['correlated'])
        self.assertFalse(result['delivery_confirmed'])
        self.assertFalse(result['retry_allowed'])
        self.assertEqual('accepted', self.state())
        self.assertEqual(1, self.refs())

    def test_response_then_signed_receipt_correlates_after_restart(self):
        self.bind(); self.f.restart()
        result = self.ingress.call()
        self.assertTrue(result['committed'])
        self.assertTrue(result['delivery_confirmed'])
        self.assertEqual(self.f.event, result['event_digest'])
        self.assertEqual(1, self.refs())
        self.assertEqual(1, self.ingress.rows())

    def test_signed_receipt_before_response_binding_reconciles(self):
        self.assertFalse(self.ingress.call()['delivery_confirmed'])
        self.f.restart()
        self.assertTrue(self.bind()['delivery_confirmed'])
        self.assertTrue(self.f.inspect()['delivery_confirmed'])

    def test_identical_response_replay_keeps_one_binding(self):
        self.assertEqual(self.bind(), self.bind())
        self.assertEqual(1, self.refs())
        self.assertEqual('accepted', self.state())

    def test_nonaccepted_http_or_unbounded_body_never_opens_database(self):
        for changes in ({'http_status': 201}, {'http_status': 400}, {'http_status': True},
                        {'response_body': b''}, {'response_body': b'x' * 4097},
                        {'response_body': b'\xff'}, {'response_body': '{}'}):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError): self.bind(**changes)
        self.assertEqual(0, self.ingress.connections)

    def test_missing_or_mismatching_contact_never_opens_database(self):
        for contacts in ([], [{}], [{'input': ingress.RECIPIENT, 'wa_id': '5511000000002'}],
                         [{'input': '5511000000002', 'wa_id': ingress.RECIPIENT}],
                         self.response()['contacts'] * 2):
            with self.subTest(contacts=contacts):
                with self.assertRaises(ValueError): self.bind(self.response() | {'contacts': contacts})
        self.assertEqual(0, self.ingress.connections)

    def test_ambiguous_provider_message_never_opens_database(self):
        for messages in ([], [None], [{'id': 'wamid.'}], [{'id': 'wamid.x\n'}],
                         self.response()['messages'] * 2,
                         [{'id': self.f.args['provider_id'], 'message_status': 'held_for_quality_assessment'}]):
            with self.subTest(messages=messages):
                with self.assertRaises(ValueError): self.bind(self.response() | {'messages': messages})
        self.assertEqual(0, self.ingress.connections)

    def test_error_or_wrong_product_response_never_opens_database(self):
        for changes in ({'error': {'message': 'synthetic-private'}}, {'messaging_product': 'other'}):
            with self.assertRaises(ValueError): self.bind(self.response() | changes)
        self.assertEqual(0, self.ingress.connections)

    def test_duplicate_and_nonfinite_json_rejected_before_database(self):
        body = json.dumps(self.response(), separators=(',', ':')).encode()
        for bad in (body.replace(b'"messaging_product":"whatsapp"',
                                b'"messaging_product":"other","messaging_product":"whatsapp"'),
                    body[:-1] + b',"extra":NaN}'):
            with self.assertRaises(ValueError): self.bind(response_body=bad)
        self.assertEqual(0, self.ingress.connections)

    def test_invalid_trusted_context_never_opens_database(self):
        for change in ({'phone_id': '99999'}, {'clinic_id': ''}, {'recipient': '+5511000000001'},
                       {'event_digest': 'invalid'}, {'digest_key': b'short'}):
            with self.assertRaises(ValueError): self.bind(**change)
        self.assertEqual(0, self.ingress.connections)

    def test_queued_or_none_event_cannot_be_promoted_to_accepted(self):
        for state in ('queued', 'none'):
            self.set_state(state)
            with self.assertRaises(ReplyBindingError): self.bind()
            self.assertEqual(state, self.state())
            self.assertEqual(0, self.refs())

    def test_trusted_response_can_reconcile_unknown_without_sending(self):
        self.set_state('unknown')
        self.assertTrue(self.bind()['acceptance_recorded'])
        self.assertEqual('accepted', self.state())
        self.assertEqual(1, self.ingress.connections)

    def test_other_clinic_event_or_recipient_cannot_bind(self):
        for change in ({'clinic_id': 'other'}, {'event_digest': 'c' * 64},
                       {'digest_key': b'other-fixture-key-with-32-bytes!!'}):
            with self.assertRaises(ReplyBindingError): self.bind(**change)
        self.assertEqual('attempted', self.state())
        self.assertEqual(0, self.refs())

    def test_new_provider_id_for_same_event_rolls_back_state_update(self):
        self.bind(); self.set_state('unknown')
        with self.assertRaises(ReplyBindingError): self.bind(self.response('wamid.OTHER'))
        self.assertEqual('unknown', self.state())
        self.assertEqual(1, self.refs())

    def test_same_provider_id_for_other_event_rolls_back_both_writes(self):
        self.bind()
        other = 'c' * 64
        self.f.add_event(event=other, sender=self.f.args['sender_digest'])
        self.f.db.commit()
        with self.assertRaises(ReplyBindingError): self.bind(event_digest=other)
        self.assertEqual('attempted', self.state(other))
        self.assertEqual(1, self.refs())

    def test_sql_failure_after_state_update_rolls_back_both_writes(self):
        self.f.db.execute("CREATE TRIGGER fail BEFORE INSERT ON nexus_family_reply_refs BEGIN SELECT RAISE(ABORT, 'synthetic-secret'); END")
        self.f.db.commit()
        with self.assertRaisesRegex(ReplyBindingError, '^Reply binding not acknowledged$'):
            self.bind()
        self.assertEqual('attempted', self.state())
        self.assertEqual(0, self.refs())

    def test_commit_failure_never_returns_success_or_partial_state(self):
        self.ingress.failure = 'before_commit'
        with self.assertRaises(ReplyBindingError): self.bind()
        self.assertEqual('attempted', self.state())
        self.assertEqual(0, self.refs())
        self.assertEqual(1, self.ingress.connections)

    def test_lost_commit_ack_is_unknown_without_automatic_retry(self):
        self.ingress.failure = 'after_commit'
        with self.assertRaises(ReplyBindingError): self.bind()
        self.assertEqual(1, self.ingress.connections)
        self.assertEqual('accepted', self.state())
        self.assertEqual(1, self.refs())
        self.ingress.failure = None
        self.assertTrue(self.bind()['committed'])
        self.assertEqual(1, self.refs())

    def test_autocommit_rejected_without_writes(self):
        with patch.object(ingress.Connection, 'autocommit', True):
            with self.assertRaises(ReplyBindingError): self.bind()
        self.assertEqual('attempted', self.state())
        self.assertEqual(0, self.refs())

    def test_database_and_result_never_expose_raw_recipient_or_provider_id(self):
        result = self.bind()
        content = '\n'.join(self.f.db.iterdump()) + json.dumps(result)
        self.assertNotIn(ingress.RECIPIENT, content)
        self.assertNotIn(self.f.args['provider_id'], content)

    def test_only_matching_outbound_id_confirms_delivery(self):
        self.bind()
        result = self.ingress.call(self.ingress.body(id='wamid.UNRELATED'))
        self.assertFalse(result['correlated'])
        self.assertFalse(self.f.inspect()['delivery_confirmed'])
        self.assertTrue(self.ingress.call()['delivery_confirmed'])
