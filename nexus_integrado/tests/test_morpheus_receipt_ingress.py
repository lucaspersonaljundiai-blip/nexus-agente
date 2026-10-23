"""Synthetic HMAC + real SQLite transactions; not Meta/PostgreSQL proof."""
import hashlib
import hmac
import json
import sqlite3
import unittest
from unittest.mock import patch

from nexus_adaptacao.family_pilot_receipt_ingress import persist_signed_receipt, ReceiptPersistenceError
import test_family_pilot_receipts as fixtures

SECRET = b'fictional-app-secret-for-local-review-12345'
RECIPIENT = '5511000000001'


class Cursor(fixtures.CursorFixture):
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.cur.close()


class Connection:
    autocommit = False
    def __init__(self, path, failure=None):
        self.db = sqlite3.connect(path)
        self.db.execute('PRAGMA foreign_keys=ON')
        self.failure = failure
    def __enter__(self):
        return self
    def cursor(self):
        return Cursor(self.db)
    def __exit__(self, kind, value, trace):
        try:
            if kind is not None or self.failure == 'before_commit':
                self.db.rollback()
                if kind is None:
                    raise OSError('synthetic-secret-before-commit')
            else:
                self.db.commit()
                if self.failure == 'after_commit':
                    raise OSError('synthetic-secret-lost-commit-ack')
        finally:
            self.db.close()


class ReceiptIngressTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ReceiptTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        digest = hmac.new(self.f.args['digest_key'],
            ('family_contact\0lab\0' + RECIPIENT).encode(), hashlib.sha256).hexdigest()
        self.f.args['sender_digest'] = digest
        self.f.db.execute('UPDATE nexus_family_pilot_events SET sender_digest=?', (digest,))
        self.f.db.commit()
        self.connections = 0
        self.failure = None
        blocker = patch('socket.socket', side_effect=AssertionError('Network forbidden'))
        blocker.start(); self.addCleanup(blocker.stop)

    def connect(self):
        self.connections += 1
        return Connection(self.f.path, self.failure)

    def body(self, **changes):
        status = {'id': self.f.args['provider_id'], 'recipient_id': RECIPIENT,
                  'status': 'delivered'} | changes
        return {'object': 'whatsapp_business_account', 'entry': [{'changes': [{
            'field': 'messages', 'value': {'messaging_product': 'whatsapp',
            'metadata': {'phone_number_id': self.f.args['phone_id']}, 'statuses': [status]}}]}]}

    def call(self, body=None, raw=None, **kwargs):
        if raw is None:
            raw = json.dumps(body if body is not None else self.body(), separators=(',', ':')).encode()
        signature = 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        args = dict(raw=raw, signature=signature, app_secret=SECRET,
            clinic_phone_ids={'lab': self.f.args['phone_id']}, clinic_id='lab',
            digest_key=self.f.args['digest_key']) | kwargs
        return persist_signed_receipt(self.connect, **args)

    def bind(self):
        self.f.bind(); self.f.db.commit()

    def rows(self):
        return self.f.db.execute('SELECT COUNT(*) FROM nexus_family_reply_receipts').fetchone()[0]

    def test_verified_delivery_visible_from_independent_connection_after_return(self):
        self.bind()
        result = self.call()
        self.assertTrue(result['committed'])
        self.assertTrue(result['delivery_confirmed'])
        self.assertEqual(self.f.event, result['event_digest'])
        self.assertEqual(1, self.rows())
        self.assertFalse(result['retry_allowed'])
        self.assertEqual(1, self.connections)

    def test_orphan_before_response_binding_reconciles_after_restart(self):
        self.assertFalse(self.call()['delivery_confirmed'])
        self.f.restart()
        self.bind()
        self.assertTrue(self.f.inspect()['delivery_confirmed'])

    def test_duplicate_webhook_remains_one_row(self):
        self.bind()
        self.assertEqual(self.call(), self.call())
        self.assertEqual(1, self.rows())

    def test_bad_signature_never_opens_database_even_with_invalid_json(self):
        with self.assertRaises(PermissionError):
            self.call(raw=b'not-json', signature='sha256=' + '0' * 64)
        self.assertEqual(0, self.connections)

    def test_signed_wrong_route_never_opens_database(self):
        body = self.body()
        body['entry'][0]['changes'][0]['value']['metadata']['phone_number_id'] = '9999999999999999'
        with self.assertRaises(PermissionError):
            self.call(body)
        self.assertEqual(0, self.connections)

    def test_mixed_or_multiple_items_rejected_before_database(self):
        for mode in ('mixed', 'batch', 'entries'):
            with self.subTest(mode=mode):
                body = self.body(); value = body['entry'][0]['changes'][0]['value']
                if mode == 'mixed': value['messages'] = [{'id': 'wamid.fake'}]
                if mode == 'batch': value['statuses'] *= 2
                if mode == 'entries': body['entry'] *= 2
                with self.assertRaises(PermissionError): self.call(body)
        self.assertEqual(0, self.connections)

    def test_message_only_cannot_be_treated_as_receipt(self):
        body = self.body(); value = body['entry'][0]['changes'][0]['value']
        value['messages'] = value.pop('statuses')
        with self.assertRaises(ValueError): self.call(body)
        self.assertEqual(0, self.connections)

    def test_malformed_identity_or_state_rejected_before_database(self):
        for change in ({'recipient_id': 'bad'}, {'recipient_id': True}, {'id': 'wamid.'},
                       {'id': 'wamid.x\n'}, {'status': 'unknown'}, {'status': []}):
            with self.subTest(change=change):
                with self.assertRaises(ValueError): self.call(self.body(**change))
        self.assertEqual(0, self.connections)

    def test_duplicate_keys_and_nonfinite_signed_json_rejected(self):
        raw = json.dumps(self.body(), separators=(',', ':')).encode()
        for bad in (raw.replace(b'"status":"delivered"', b'"status":"sent","status":"delivered"'),
                    raw.replace(b'"status":"delivered"', b'"status":"delivered","extra":NaN')):
            with self.assertRaises(ValueError): self.call(raw=bad)
        self.assertEqual(0, self.connections)

    def test_other_recipient_cannot_confirm_bound_reply(self):
        self.bind()
        self.assertFalse(self.call(self.body(recipient_id='5511000000002'))['correlated'])
        self.assertFalse(self.f.inspect()['delivery_confirmed'])

    def test_different_digest_key_cannot_confirm_bound_reply(self):
        self.bind()
        self.assertFalse(self.call(digest_key=b'other-fictional-key-123456789012345')['correlated'])
        self.assertFalse(self.f.inspect()['delivery_confirmed'])

    def test_commit_failure_never_returns_success_or_leaves_rows(self):
        self.failure = 'before_commit'
        with self.assertRaisesRegex(ReceiptPersistenceError, '^Receipt persistence not acknowledged$'):
            self.call()
        self.assertEqual(0, self.rows())
        self.assertEqual(1, self.connections)

    def test_lost_commit_ack_never_retries_and_replay_is_idempotent(self):
        self.bind(); self.failure = 'after_commit'
        with self.assertRaises(ReceiptPersistenceError): self.call()
        self.assertEqual(1, self.connections)
        self.assertEqual(1, self.rows())
        self.failure = None
        self.assertTrue(self.call()['delivery_confirmed'])
        self.assertEqual(1, self.rows())

    def test_sql_failure_rolls_back_and_is_sanitized(self):
        self.f.db.execute("CREATE TRIGGER fail BEFORE INSERT ON nexus_family_reply_receipts BEGIN SELECT RAISE(ABORT, 'synthetic-private-detail'); END")
        self.f.db.commit()
        with self.assertRaisesRegex(ReceiptPersistenceError, '^Receipt persistence not acknowledged$'):
            self.call()
        self.assertEqual(0, self.rows())

    def test_autocommit_is_rejected_without_writes(self):
        with patch.object(Connection, 'autocommit', True):
            with self.assertRaises(ReceiptPersistenceError): self.call()
        self.assertEqual(0, self.rows())

    def test_no_raw_provider_or_recipient_in_database_or_result(self):
        self.bind(); result = self.call()
        dumped = '\n'.join(self.f.db.iterdump()) + json.dumps(result)
        for raw in (RECIPIENT, self.f.args['provider_id'], SECRET.decode()):
            self.assertNotIn(raw, dumped)

    def test_failed_receipt_never_authorizes_retry_or_delivery(self):
        self.bind(); result = self.call(self.body(status='failed'))
        self.assertFalse(result['delivery_confirmed'])
        self.assertFalse(result['retry_allowed'])
        self.assertTrue(result['failure_observed'])
