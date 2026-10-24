"""Synthetic signed messages + real AES, scripted DBAPI; NOT PG concurrency proof."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import hmac
import json
import unittest

from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_adaptacao.meta_authenticated_ingress_pg import (
    PostgresAuthenticatedMetaIngress, IngressUnavailable)

NOW = datetime(2026, 10, 24, 11, 0, tzinfo=timezone.utc)
SECRET = b'synthetic-app-secret-not-real-00001'


class Keys:
    def active(self): return 'synthetic', b'e' * 32
    def get(self, key_id):
        if key_id != 'synthetic': raise ValueError()
        return b'e' * 32


class DB:
    def __init__(self):
        self.rows = {}
        self.calls = []
        self.connections = 0
        self.commits = 0
        self.lose_ack = False
        self.corrupt_readback = False
    def connect(self):
        self.connections += 1
        return Connection(self)


class Connection:
    autocommit = False
    def __init__(self, db):
        self.db = db
        self.rows = deepcopy(db.rows)
        self.dirty = False
    def cursor(self): return Cursor(self)
    def commit(self):
        self.db.commits += 1
        if self.dirty:
            self.db.rows = self.rows
            if self.db.lose_ack: raise TimeoutError('Synthetic unknown commit')
    def rollback(self): pass
    def close(self): pass


class Cursor:
    def __init__(self, connection): self.connection = connection
    def close(self): pass
    def fetchone(self): return self.row
    def execute(self, sql, params=()):
        con = self.connection
        con.db.calls.append(sql)
        if sql == 'SHOW transaction_isolation': self.row = ('read committed',)
        elif sql == 'SELECT clock_timestamp()': self.row = (NOW,)
        elif sql.lstrip().startswith('INSERT INTO'):
            locator, ref, now, *envelope = params
            if locator not in con.rows:
                con.rows[locator] = (ref, now, *envelope)
                con.dirty = True
            self.row = None
        elif sql.startswith('SELECT ingress_ref'):
            self.row = con.rows.get(params[0])
            if self.row and con.db.corrupt_readback and not con.dirty:
                self.row = (*self.row[:-1], b'corrupt')
        else: raise AssertionError('Unexpected synthetic DB statement')


class IngressTests(unittest.TestCase):
    def setUp(self): self.db = DB()
    def service(self, **changes):
        kwargs = dict(connect=self.db.connect, cipher=EnvelopeCipher(Keys()),
            index_key=b'i' * 32, app_secret=SECRET,
            clinic_phone_ids={'clinic': '12345678901'}, routing_revision='routing-1',
            clock=lambda: NOW, enabled=True)
        kwargs.update(changes)
        return PostgresAuthenticatedMetaIngress(**kwargs)
    def payload(self):
        return {'object': 'whatsapp_business_account', 'entry': [{'id': 'wrapper-1',
            'changes': [{'field': 'messages', 'value': {'messaging_product': 'whatsapp',
                'metadata': {'phone_number_id': '12345678901'}, 'messages': [{
                    'id': 'wamid.synthetic-1', 'from': '5511999990000',
                    'timestamp': str(int(NOW.timestamp())), 'type': 'text',
                    'text': {'body': 'synthetic action'}}]}}]}]}
    def signed(self, value):
        raw = json.dumps(value, separators=(',', ':')).encode()
        return raw, 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
    def message(self, payload): return payload['entry'][0]['changes'][0]['value']['messages'][0]

    def test_commit_readback_private_receipt_and_wrapper_redelivery(self):
        service = self.service()
        payload = self.payload()
        receipt = service.capture(*self.signed(payload))
        self.assertEqual(self.db.connections, 2)
        self.assertEqual(receipt.clinic_id, 'clinic')
        self.assertNotIn('5511999990000', repr(receipt))
        self.assertFalse(hasattr(receipt, 'text'))
        self.assertFalse(hasattr(receipt, 'patient_ref'))
        payload['entry'][0]['id'] = 'different-delivery-wrapper'
        value = payload['entry'][0]['changes'][0]['value']
        value['contacts'] = [{'profile': {'name': 'synthetic omitted profile'}}]
        second = service.capture(*self.signed(payload))
        self.assertEqual(receipt, second)
        self.assertEqual(len(self.db.rows), 1)
        self.assertTrue(all('synthetic action' not in sql for sql in self.db.calls))

    def test_content_sender_and_reply_context_collisions_fail(self):
        service = self.service()
        service.capture(*self.signed(self.payload()))
        for field, value in [('text', {'body': 'different synthetic action'}),
                             ('from', '5511888880000'),
                             ('context', {'id': 'wamid.synthetic-reply'})]:
            payload = self.payload()
            self.message(payload)[field] = value
            with self.subTest(field=field), self.assertRaises(IngressUnavailable):
                service.capture(*self.signed(payload))
        self.assertEqual(len(self.db.rows), 1)

    def test_disabled_invalid_hmac_duplicate_json_never_touch_db(self):
        raw, signature = self.signed(self.payload())
        with self.assertRaises(IngressUnavailable): self.service(enabled=False).capture(raw, signature)
        with self.assertRaises(IngressUnavailable): self.service().capture(raw, 'sha256=' + '0' * 64)
        duplicated = raw.replace(b'"type":"text"', b'"type":"text","type":"text"')
        signed = 'sha256=' + hmac.new(SECRET, duplicated, hashlib.sha256).hexdigest()
        with self.assertRaises(IngressUnavailable): self.service().capture(duplicated, signed)
        self.assertEqual(self.db.connections, 0)

    def test_unsupported_status_batch_channel_and_message_fields_rejected(self):
        variants = []
        payload = self.payload()
        payload['entry'][0]['changes'][0]['value']['metadata']['phone_number_id'] = '99999999999'
        variants.append(payload)
        payload = self.payload()
        self.message(payload)['type'] = 'interactive'
        variants.append(payload)
        payload = self.payload()
        self.message(payload)['context'] = None
        variants.append(payload)
        payload = self.payload()
        value = payload['entry'][0]['changes'][0]['value']
        value['statuses'] = [{'status': 'read'}]
        variants.append(payload)
        payload = self.payload()
        payload['entry'].append(deepcopy(payload['entry'][0]))
        variants.append(payload)
        for payload in variants:
            with self.assertRaises(IngressUnavailable): self.service().capture(*self.signed(payload))
        self.assertEqual(self.db.connections, 0)

    def test_lost_commit_ack_and_corrupt_independent_readback_never_ack(self):
        self.db.lose_ack = True
        with self.assertRaisesRegex(IngressUnavailable, '^Ingress unavailable; reconcile uncertain receipt$'):
            self.service().capture(*self.signed(self.payload()))
        self.assertEqual(self.db.connections, 1)
        self.assertEqual(len(self.db.rows), 1)  # committed despite missing ACK; no retry
        self.db = DB()
        self.db.corrupt_readback = True
        with self.assertRaises(IngressUnavailable): self.service().capture(*self.signed(self.payload()))
        self.assertEqual(self.db.connections, 2)

    def test_reply_context_from_is_metadata_and_collision_bound(self):
        payload = self.payload()
        self.message(payload)['context'] = {'id': 'wamid.synthetic-reply',
                                            'from': '5511222220000'}
        service = self.service()
        receipt = service.capture(*self.signed(payload))
        locator, row = next(iter(self.db.rows.items()))
        data = service._store._open('meta-authenticated-ingress-v1', locator, row[2:])
        self.assertEqual(data['logical']['reply_context_from'], '5511222220000')
        self.assertEqual(data['logical']['sender'], '5511999990000')
        self.assertEqual(receipt.channel_sender_ref, data['sender_ref'])
        self.message(payload)['context']['from'] = '5511333330000'
        with self.assertRaises(IngressUnavailable): service.capture(*self.signed(payload))
        self.message(payload)['context']['from'] = None
        before = self.db.connections
        with self.assertRaises(IngressUnavailable): service.capture(*self.signed(payload))
        self.assertEqual(self.db.connections, before)

    def test_context_retained_encrypted_and_clock_rollback_rejected(self):
        payload = self.payload()
        self.message(payload)['context'] = {'id': 'wamid.synthetic-reply'}
        receipt = self.service().capture(*self.signed(payload))
        self.assertTrue(receipt.ingress_ref)
        locator, row = next(iter(self.db.rows.items()))
        data = self.service()._store._open('meta-authenticated-ingress-v1', locator, row[2:])
        self.assertEqual(data['logical']['reply_context_id'], 'wamid.synthetic-reply')
        self.assertNotIn('contacts', data)
        with self.assertRaises(IngressUnavailable):
            self.service(clock=lambda: NOW.replace(hour=12)).capture(*self.signed(payload))


if __name__ == '__main__': unittest.main()
