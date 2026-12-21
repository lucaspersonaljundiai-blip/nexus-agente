"""Delivery statuses with no owning attendance: retry briefly, then acknowledge and drop.

No database, no network: fictitious numbers and in-memory fakes only.
"""
import hashlib
import hmac
import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

from scripts.v8_multi_ingress import V8MultiIngress

SECRET, KEY, PHONE = b'a' * 32, b'd' * 32, '1368227223044885'
SENDER = '5511911110001'
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def status_envelope(age):
    raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [{'field': 'messages', 'value': {
        'messaging_product': 'whatsapp', 'metadata': {'phone_number_id': PHONE},
        'statuses': [{'id': 'wamid.S1', 'recipient_id': SENDER, 'status': 'delivered',
                      'timestamp': str(int((NOW - age).timestamp()))}]}}]}]}).encode()
    return raw, 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()


class Store:
    def __init__(self, route=None):
        self.route, self.queued = route, []

    def snapshot(self, *a):
        return None

    def latest_for_sender(self, **kw):
        return None

    def enqueue_raw(self, identity, **kw):
        self.queued.append(identity)
        return {'status': 'ENQUEUED'}

    def prepare_once(self, *a, **kw):
        raise AssertionError('a status never opens an attendance')

    def receipt_route(self, *a, **kw):
        return self.route

    def enqueue_unrouted(self, **kw):
        raise AssertionError('a status is never queued as unrouted')


class OrphanStatus(unittest.TestCase):
    def receive(self, age, route=None):
        self.store = Store(route)
        ingress = V8MultiIngress(store=self.store, intake_store=self.store, app_secret=SECRET, digest_key=KEY,
            base_binding=dict(clinic_id='clinic-x', calendar_id='cal-x', professional_sender='5511900000099',
                              phone_id=PHONE), clock=lambda: NOW)
        out = io.StringIO()
        with redirect_stdout(out):
            result = ingress.receive(*status_envelope(age))
        return result, out.getvalue().strip()

    def test_recent_orphan_status_is_still_retried(self):
        for age in (timedelta(0), timedelta(minutes=59, seconds=59)):
            with self.subTest(age=age):
                self.assertEqual(self.receive(age), ('NOT_COMMITTED', 'V8_MULTI_STATUS_NO_OWNER'))

    def test_old_orphan_status_is_dropped_without_storing(self):
        for age in (timedelta(hours=1), timedelta(days=5)):
            with self.subTest(age=age):
                self.assertEqual(self.receive(age), ('DROPPED_ORPHAN_STATUS', 'V8_MULTI_STATUS_ORPHAN_DROPPED'))
                self.assertEqual(self.store.queued, [])

    def test_old_status_with_an_owner_is_still_stored(self):
        result, _ = self.receive(timedelta(days=5), route={'kind': 'INTAKE', 'id': 'v8s-fake'})
        self.assertEqual(result, 'ENQUEUED')
        self.assertEqual(self.store.queued, ['v8s-fake'])


if __name__ == '__main__':
    unittest.main()
