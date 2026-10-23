"""Tenant-isolation regressions against real PG and unchanged candidate/runtime.

Extends the existing fixture only. Grants, patient consent and HTTP are synthetic.
No authentication endpoint, real provider or PostgreSQL RLS claim is made.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import hmac
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.morpheus_published_booking_pg_suite import (
    CompositionTests, EVENT, KEY, PHONE, PROVIDER, RECIPIENT, calendar, ledger,
    send_prepared_reply_once,
)
from trinity_booking_boundary import coordinate_booking, may_confirm_patient
from trinity_calendar_adapter import CandidateWriterAdapter
from trinity_pg_booking_store import PostgresBookingStore

OTHER = 'clinic-b'


class MulticlinicTests(CompositionTests):
    def peer(self):
        intent = replace(self.cal.intent, clinic_id=OTHER,
                         calendar_id='other-calendar@example.invalid')
        grant = replace(self.cal.grant, clinic_id=OTHER, calendar_id=intent.calendar_id)
        provider = calendar.FakeCalendar()
        store = PostgresBookingStore(self.connect, OTHER)
        candidate = self.cal.candidate(grant=grant, transport=provider)
        return intent, provider, store, CandidateWriterAdapter(candidate, intent)

    def inspect_receipt(self, clinic):
        with self.connect() as conn:
            with conn.cursor() as cur:
                return ledger.inspect_reply_receipts(cur, clinic_id=clinic, event_digest=EVENT)

    def test_tenant_parallel_identical_ids_are_independent(self):
        intent, provider, store, writer = self.peer()
        barrier = threading.Barrier(2)
        def first():
            barrier.wait(timeout=5)
            return self.coordinate()
        def second():
            barrier.wait(timeout=5)
            return coordinate_booking(intent.booking_id, 'fixture-slot', store, writer)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(first), pool.submit(second)]
            results = [f.result(timeout=15) for f in futures]
        self.assertEqual([r.state for r in results], ['applied', 'applied'])
        self.assertNotEqual(results[0].event_id, results[1].event_id)
        self.assertEqual(self.store.read(intent.booking_id), results[0])
        self.assertEqual(store.read(intent.booking_id), results[1])
        self.assertEqual((len(self.cal.provider.writes), len(provider.writes)), (1, 1))

    def test_tenant_cannot_read_or_finalize_other_claim(self):
        booking = self.cal.intent.booking_id
        self.assertTrue(self.store.claim(booking, 'fixture-slot'))
        other = PostgresBookingStore(self.connect, OTHER)
        self.assertIsNone(other.read(booking))
        self.assertFalse(other.finalize(booking, 'applied', 'foreign-event'))
        self.assertEqual(self.store.read(booking).state, 'claimed')
        self.assertTrue(self.store.finalize(booking, 'applied', self.cal.intent.event_id))
        self.assertIsNone(other.read(booking))
        self.assertEqual(self.store.read(booking).event_id, self.cal.intent.event_id)

    def test_tenant_finalize_failure_does_not_corrupt_peer(self):
        intent, provider, store, writer = self.peer()
        other = coordinate_booking(intent.booking_id, 'fixture-slot', store, writer)
        self.fault = ('finalize', 'before')
        result = self.coordinate()
        self.fault = None
        self.assertEqual(result.state, 'unknown')
        self.assertFalse(may_confirm_patient(result))
        self.assertEqual(self.store.read(result.booking_id).state, 'claimed')
        self.assertEqual(store.read(intent.booking_id), other)
        self.assertEqual(other.state, 'applied')
        self.assertEqual((len(self.cal.provider.writes), len(provider.writes)), (1, 1))

    def test_tenant_wrong_grant_blocks_provider_and_confirmation(self):
        wrong = replace(self.cal.grant, clinic_id=OTHER)
        writer = CandidateWriterAdapter(self.cal.candidate(grant=wrong), self.cal.intent)
        result = coordinate_booking(self.cal.intent.booking_id, 'fixture-slot', self.store, writer)
        self.assertFalse(may_confirm_patient(result))
        self.assertNotEqual(result.state, 'applied')
        self.assertEqual(self.cal.provider.calls, [])
        self.assertEqual(self.store.read(result.booking_id).state, result.state)

    def test_tenant_wrong_calendar_blocks_provider_and_confirmation(self):
        wrong = replace(self.cal.intent, calendar_id='foreign-calendar@example.invalid')
        result = self.coordinate(wrong)
        self.assertFalse(may_confirm_patient(result))
        self.assertNotEqual(result.state, 'applied')
        self.assertEqual(self.cal.provider.calls, [])
        self.assertEqual(self.store.read(result.booking_id).state, result.state)

    def test_tenant_signed_receipt_other_route_does_not_confirm(self):
        self.prepare_reply(self.coordinate())
        self.send_and_bind()
        # Enroll the synthetic peer so this reaches receipt persistence,
        # rather than the expected fail-closed path for unknown contacts.
        peer_contact = hmac.new(KEY, ('family_contact\0' + OTHER + '\0' + RECIPIENT).encode(),
                                hashlib.sha256).hexdigest()
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute('INSERT INTO nexus_family_pilot_contacts VALUES (%s,%s,TRUE,%s)',
                            (OTHER, peer_contact, 'PAI'))
        env = self.env()
        env['NEXUS_META_CLINIC_PHONE_IDS_JSON'] = json.dumps({OTHER: PHONE})
        with patch.object(self, 'env', return_value=env):
            self.assertFalse(self.receipt()['delivery_confirmed'])
        self.assertFalse(self.inspect_receipt(self.clinic)['delivery_confirmed'])
        self.assertFalse(self.inspect_receipt(OTHER)['correlated'])
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT DISTINCT clinic_id FROM nexus_family_reply_receipts')
                self.assertEqual(cur.fetchall(), [(OTHER,)])
        self.assertTrue(self.receipt()['delivery_confirmed'])
        self.assertEqual(self.meta_attempts, 1)

    def test_tenant_same_provider_id_and_digest_do_not_cross_bind(self):
        self.prepare_reply(self.coordinate())
        self.send_and_bind()
        # Even a verified primitive call with the identical contact digest and
        # provider ID cannot cross the clinic boundary. No signature is claimed.
        with self.connect() as conn:
            with conn.cursor() as cur:
                result = ledger.record_verified_receipt(cur, provider_state='delivered',
                    clinic_id=OTHER, phone_id=PHONE, sender_digest=self.contact,
                    provider_id=PROVIDER, digest_key=KEY)
                self.assertFalse(result['correlated'])
                self.assertFalse(result['delivery_confirmed'])
        self.assertFalse(self.inspect_receipt(self.clinic)['delivery_confirmed'])
        self.assertTrue(self.receipt()['delivery_confirmed'])

    def test_tenant_other_clinic_cannot_send_queued_reply(self):
        self.prepare_reply(self.coordinate())
        with patch.dict('sys.modules', {'psycopg': SimpleNamespace(connect=self.connect)}), \
                patch('urllib.request.build_opener', side_effect=AssertionError('No HTTP allowed')):
            with self.assertRaises(PermissionError):
                send_prepared_reply_once(self.env(), clinic_id=OTHER,
                                         sender=RECIPIENT, event_digest=EVENT)
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT delivery_state FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s',
                            (self.clinic, EVENT))
                self.assertEqual(cur.fetchone(), ('queued',))
        self.assertTrue(self.send_and_bind()['meta_accepted'])
        self.assertEqual(self.meta_attempts, 1)

    def test_tenant_concurrent_foreign_receipts_remain_uncorrelated(self):
        self.prepare_reply(self.coordinate())
        self.send_and_bind()
        barrier = threading.Barrier(3)
        def record(_):
            barrier.wait(timeout=5)
            with self.connect() as conn:
                with conn.cursor() as cur:
                    return ledger.record_verified_receipt(cur, provider_state='delivered',
                        clinic_id=OTHER, phone_id=PHONE, sender_digest=self.contact,
                        provider_id=PROVIDER, digest_key=KEY)
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(record, range(3)))
        self.assertTrue(all(not r['correlated'] and not r['delivery_confirmed'] for r in results))
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT count(*) FROM nexus_family_reply_receipts WHERE clinic_id=%s', (OTHER,))
                self.assertEqual(cur.fetchone(), (1,))
        self.assertFalse(self.inspect_receipt(self.clinic)['delivery_confirmed'])
        self.assertTrue(self.receipt()['delivery_confirmed'])


# Select this block explicitly: inherited creation cases already have evidence.
CASE_NAMES = tuple(sorted(n for n in MulticlinicTests.__dict__ if n.startswith('test_tenant_')))
CASE_COUNT = len(CASE_NAMES)


def multiclinic_suite(database):
    MulticlinicTests.database = database
    return unittest.TestSuite(MulticlinicTests(name) for name in CASE_NAMES)
