"""Authenticated WSGI receipt batches, real SQL transactions and no network."""
import json
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

import test_operator_whatsapp_send as operator_tests
import test_operator_whatsapp_split_mount as mount_tests
from nexus_adaptacao import operator_whatsapp_send as sender


class ProfessionalBatchTests(unittest.TestCase):
    def setUp(self):
        self.operator = operator_tests.OperatorSenderTests('runTest')
        self.operator.setUp()
        self.addCleanup(self.operator.doCleanups)
        self.host = mount_tests.OperatorSplitMountTests('runTest')
        self.host.setUp()
        self.addCleanup(self.host.doCleanups)
        self.host.env.update(self.operator.env)
        with patch.object(sender, '_post_once', return_value=('accepted', 'wamid.batch-fixture', None)):
            self.assertTrue(sender.send_once(self.operator.config, self.operator.doc)['provider_accepted'])

    def body(self, *statuses):
        envelope = json.loads(self.host.raw)
        value = envelope['entry'][0]['changes'][0]['value']
        value['statuses'] = [{'id': 'wamid.batch-fixture', 'recipient_id': self.operator.doc['to'],
                              'status': state} for state in statuses]
        return envelope, value

    def receipt_count(self):
        with closing(sqlite3.connect(self.operator.path)) as db:
            return db.execute('SELECT count(*) FROM nexus_operator_whatsapp_receipts').fetchone()[0]

    def test_known_signed_batch_and_replay_observe_delivery_once(self):
        payload, _ = self.body('sent', 'delivered', 'delivered', 'read')
        raw = json.dumps(payload).encode()
        with patch.object(sender, '_post_once', side_effect=AssertionError('receipt sent a message')):
            for _ in range(2):
                self.assertEqual('200 OK', self.host.request(raw=raw)['status'])
            status = sender.status(self.operator.config, self.operator.doc['request_id'])
        self.assertTrue(status['delivery_confirmed'])
        self.assertTrue(status['read_confirmed'])
        self.assertEqual(3, self.receipt_count())

    def test_unknown_id_malformed_status_wrong_owner_or_mixed_message_writes_nothing(self):
        for variant in ('unknown', 'invalid', 'recipient', 'message', 'signature'):
            with self.subTest(variant=variant):
                payload, value = self.body('sent', 'delivered')
                second = value['statuses'][1]
                if variant == 'unknown': second['id'] = 'wamid.unrelated'
                elif variant == 'invalid': second['status'] = 'invented'
                elif variant == 'recipient': second['recipient_id'] = '5511900000002'
                elif variant == 'message': value['messages'] = [{'type': 'text'}]
                signature = 'sha256=' + '0' * 64 if variant == 'signature' else None
                result = self.host.request(raw=json.dumps(payload).encode(), signature=signature)
                self.assertNotEqual('200 OK', result['status'])
                self.assertEqual(0, self.receipt_count())

    def test_two_different_bound_attempts_keep_their_own_delivery_state(self):
        other = dict(self.operator.doc, request_id='greeting-fixture-002')
        with patch.object(sender, '_post_once', return_value=('accepted', 'wamid.second-fixture', None)):
            self.assertTrue(sender.send_once(self.operator.config, other)['provider_accepted'])
        payload, value = self.body('delivered', 'failed')
        value['statuses'][1].update(id='wamid.second-fixture', errors=[{'code': 131047}])
        self.assertEqual('200 OK', self.host.request(raw=json.dumps(payload).encode())['status'])
        first = sender.status(self.operator.config, self.operator.doc['request_id'])
        second = sender.status(self.operator.config, other['request_id'])
        self.assertTrue(first['delivery_confirmed'])
        self.assertEqual(('failed', 131047, False),
                         (second['state'], second['provider_error_code'], second['delivery_confirmed']))

    def test_multi_entry_and_multi_change_include_every_known_status(self):
        payload, value = self.body('sent', 'delivered', 'read')
        first, second, third = value['statuses']
        value['statuses'] = [first]
        def change(item):
            return {'field': 'messages', 'value': dict(value, statuses=[item])}
        payload['entry'][0]['changes'].append(change(second))
        payload['entry'].append({'changes': [change(third)]})
        self.assertEqual('200 OK', self.host.request(raw=json.dumps(payload).encode())['status'])
        self.assertEqual(3, self.receipt_count())

    def test_only_entirely_unrelated_batch_may_reach_lab_ack(self):
        self.host.env.update(NEXUS_META_SANDBOX_ACK='1', NEXUS_META_ALLOWED_TEST_SENDER=self.operator.doc['to'])
        payload, value = self.body('sent', 'delivered')
        value['statuses'][1]['id'] = 'wamid.unbound'
        with patch('nexus_adaptacao.meta_test_pg_inbox.ingest_test_message',
                   return_value={'ack_authorized': True}) as fallback:
            self.assertEqual('503 Service Unavailable', self.host.request(raw=json.dumps(payload).encode())['status'])
            fallback.assert_not_called()
            value['statuses'][0]['id'] = 'wamid.unbound2'
            self.assertEqual('200 OK', self.host.request(raw=json.dumps(payload).encode())['status'])
            fallback.assert_called_once()
        self.assertEqual(0, self.receipt_count())

    def test_early_unbound_attempt_missing_config_or_known_status_mixed_with_message_cannot_ack(self):
        self.host.env.update(NEXUS_META_SANDBOX_ACK='1', NEXUS_META_ALLOWED_TEST_SENDER=self.operator.doc['to'])
        initial_token = self.host.env['NEXUS_OPERATOR_WHATSAPP_TOKEN_SHA256']
        payload, value = self.body('sent', 'delivered')
        with patch('nexus_adaptacao.meta_test_pg_inbox.ingest_test_message',
                   return_value={'ack_authorized': True}) as fallback:
            self.host.env['NEXUS_OPERATOR_WHATSAPP_TOKEN_SHA256'] = ''
            self.assertEqual('503 Service Unavailable', self.host.request(raw=json.dumps(payload).encode())['status'])
            self.host.env['NEXUS_OPERATOR_WHATSAPP_TOKEN_SHA256'] = initial_token
            value['messages'] = [{'type': 'text'}]
            self.assertEqual('503 Service Unavailable', self.host.request(raw=json.dumps(payload).encode())['status'])
            del value['messages']
            for row in value['statuses']:
                row['id'] = 'wamid.synthetic-early'
            with patch.object(sender, '_post_once', return_value=('unknown', None, None)):
                sender.send_once(self.operator.config, dict(self.operator.doc, request_id='synthetic-pending-1'))
            self.assertEqual('503 Service Unavailable', self.host.request(raw=json.dumps(payload).encode())['status'])
            fallback.assert_not_called()
        self.assertEqual(0, self.receipt_count())

    def test_failure_in_second_insert_rolls_back_first_before_ack(self):
        payload, _ = self.body('sent', 'delivered')
        with closing(sqlite3.connect(self.operator.path)) as db, db:
            db.execute("""CREATE TRIGGER fixture_failure BEFORE INSERT ON nexus_operator_whatsapp_receipts
                       WHEN NEW.provider_state='sent' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        self.host.env.update(NEXUS_META_SANDBOX_ACK='1', NEXUS_META_ALLOWED_TEST_SENDER=self.operator.doc['to'])
        with patch('nexus_adaptacao.meta_test_pg_inbox.ingest_test_message',
                   return_value={'ack_authorized': True}) as other_receiver:
            result = self.host.request(raw=json.dumps(payload).encode())
        self.assertEqual('503 Service Unavailable', result['status'])
        self.assertEqual('300', result['headers']['Retry-After'])
        other_receiver.assert_not_called()
        self.assertEqual(0, self.receipt_count())
