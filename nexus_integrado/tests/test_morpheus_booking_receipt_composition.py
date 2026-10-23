"""Real candidate composition, SQLite SQL shim, fake Google/Meta: NOT live E2E.

SQLite BEGIN IMMEDIATE serializes this fixture; it is not evidence of PostgreSQL
locking. Trusted grants, patient confirmation and outbound event preparation are
fixtures. No runtime routes are activated and every network socket is blocked.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_calendar_write_candidate as calendar
from trinity_booking_boundary import coordinate_booking, may_confirm_patient
from trinity_calendar_adapter import CandidateWriterAdapter
from trinity_pg_booking_store import PostgresBookingStore
from nexus_adaptacao import family_pilot_receipts as ledger
from nexus_adaptacao.family_pilot_send_once import send_prepared_reply_once
from nexus_adaptacao.family_pilot_reply_binding import persist_accepted_reply
from nexus_adaptacao.family_pilot_receipt_ingress import persist_signed_receipt

RECIPIENT = '5511000000001'
PHONE = '1368227223044885'
KEY = b'fictional-composition-digest-key-123456789'
SECRET = b'fictional-composition-app-secret-123456'
EVENT = 'b' * 64
PROVIDER = 'wamid.COMPOSITION_FIXTURE'


class Cursor:
    def __init__(self, connection):
        self.connection = connection
        self.cur = connection.db.cursor()
    def __enter__(self): return self
    def __exit__(self, *args): self.cur.close()
    def execute(self, sql, args=()):
        if 'INSERT INTO trinity_test_booking_claim' in sql: self.connection.phase = 'claim'
        if 'UPDATE trinity_test_booking_claim' in sql: self.connection.phase = 'finalize'
        sql = sql.replace('%s', '?').replace('FOR UPDATE OF e', '')
        self.cur.execute(sql, args)
        return self
    def fetchone(self): return self.cur.fetchone()
    def fetchall(self): return self.cur.fetchall()
    @property
    def rowcount(self): return self.cur.rowcount


class Connection:
    autocommit = False
    def __init__(self, owner):
        self.owner, self.phase = owner, None
        self.db = sqlite3.connect(owner.path, timeout=5)
        self.db.create_function('now', 0, lambda: '2026-10-23T15:00:00Z')
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.execute('BEGIN IMMEDIATE')
    def __enter__(self): return self
    def cursor(self): return Cursor(self)
    def commit(self):
        fault = self.owner.fault
        if fault == (self.phase, 'before'):
            raise OSError('synthetic commit failure')
        self.db.commit()
        if fault == (self.phase, 'after'):
            raise OSError('synthetic lost commit acknowledgement')
    def __exit__(self, kind, value, trace):
        try:
            if kind is None: self.commit()
            else: self.db.rollback()
        finally:
            self.db.close()


class CompositionTests(unittest.TestCase):
    def setUp(self):
        self.cal = calendar.CalendarCandidateTests()
        self.cal.setUp()
        self.addCleanup(self.cal.doCleanups)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / 'composition.sqlite')
        self.fault = None
        self.meta_attempts = 0
        self.clinic = self.cal.intent.clinic_id
        self.contact = hmac.new(KEY, ('family_contact\0' + self.clinic + '\0' + RECIPIENT).encode(), hashlib.sha256).hexdigest()
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute('''CREATE TABLE trinity_test_booking_claim (
                    clinic_id TEXT, booking_id TEXT, slot_key TEXT, state TEXT,
                    event_id TEXT, updated_at TEXT,
                    PRIMARY KEY(clinic_id,booking_id), UNIQUE(clinic_id,slot_key))''')
                cur.execute('''CREATE TABLE nexus_family_pilot_events (
                    clinic_id TEXT, event_digest TEXT, sender_digest TEXT,
                    reply_text TEXT, delivery_state TEXT,
                    PRIMARY KEY(clinic_id,event_digest))''')
                cur.execute('''CREATE TABLE nexus_family_pilot_contacts (
                    clinic_id TEXT, contact_digest TEXT, consent_confirmed BOOLEAN, role TEXT,
                    PRIMARY KEY(clinic_id,contact_digest))''')
                ledger.install_schema(cur)
                cur.execute('INSERT INTO nexus_family_pilot_contacts VALUES (%s,%s,TRUE,%s)',
                            (self.clinic, self.contact, 'PAI'))
        self.store = PostgresBookingStore(self.connect, self.clinic)

    def connect(self, *args, **kwargs): return Connection(self)

    def coordinate(self, intent=None, guard=None, transport=None):
        intent = intent or self.cal.intent
        writer = CandidateWriterAdapter(self.cal.candidate(guard=guard, transport=transport), intent)
        # Exact immutable slot fixture; overlap/range locking is outside this test.
        return coordinate_booking(intent.booking_id, 'fixture-slot', self.store, writer)

    def prepare_reply(self, outcome):
        if not may_confirm_patient(outcome): return False
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute('INSERT INTO nexus_family_pilot_events VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                            (self.clinic, EVENT, self.contact, 'Confirmacao ficticia', 'queued'))
        return True

    def response(self):
        return json.dumps({'messaging_product': 'whatsapp',
            'contacts': [{'input': RECIPIENT, 'wa_id': RECIPIENT}],
            'messages': [{'id': PROVIDER}]}).encode()

    def send_and_bind(self):
        owner = self
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, count): return owner.response()
        def open_request(request, timeout):
            with sqlite3.connect(self.path) as db:
                self.assertEqual(db.execute('SELECT delivery_state FROM nexus_family_pilot_events').fetchone(), ('attempted',))
            self.meta_attempts += 1
            self.assertEqual(json.loads(request.data)['to'], RECIPIENT)
            return Response()
        env = {'NEXUS_META_FAMILY_PILOT_ENABLED': '1', 'NEXUS_META_FAMILY_PILOT_SEND_ENABLED': '1',
               'NEXUS_META_FAMILY_SEND_APPROVED': '1', 'NEXUS_FAMILY_SEND_ALLOWED_ROLE': 'PAI',
               'NEXUS_META_TEST_PHONE_NUMBER_ID': PHONE, 'NEXUS_META_EVENT_DIGEST_KEY': KEY.decode(),
               'NEXUS_META_ACCESS_TOKEN': 'fictional-token-never-real-' + 'x' * 32,
               'NEXUS_META_GRAPH_VERSION': 'v24.0', 'NEXUS_META_POSTGRES_DSN': 'postgresql://fixture.invalid/unused'}
        with patch.dict('sys.modules', {'psycopg': SimpleNamespace(connect=self.connect)}), \
                patch('urllib.request.build_opener', return_value=SimpleNamespace(open=open_request)):
            accepted = send_prepared_reply_once(env, clinic_id=self.clinic, sender=RECIPIENT, event_digest=EVENT)
        self.assertTrue(accepted['meta_accepted'])
        return persist_accepted_reply(self.connect, http_status=200, response_body=self.response(),
            clinic_id=self.clinic, phone_id=PHONE, recipient=RECIPIENT, event_digest=EVENT, digest_key=KEY)

    def receipt(self, signature=None):
        raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [{
            'field': 'messages', 'value': {'messaging_product': 'whatsapp',
            'metadata': {'phone_number_id': PHONE}, 'statuses': [{'id': PROVIDER,
            'recipient_id': RECIPIENT, 'status': 'delivered'}]}}]}]}).encode()
        sig = signature or 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        return persist_signed_receipt(self.connect, raw=raw, signature=sig, app_secret=SECRET,
            clinic_phone_ids={self.clinic: PHONE}, clinic_id=self.clinic, digest_key=KEY)

    def test_create_commit_single_reply_and_correlated_receipt(self):
        outcome = self.coordinate()
        self.assertTrue(self.prepare_reply(outcome))
        self.assertEqual(self.store.read(outcome.booking_id).event_id, outcome.event_id)
        self.assertFalse(self.send_and_bind()['delivery_confirmed'])
        self.assertTrue(self.receipt()['delivery_confirmed'])
        with self.assertRaises(PermissionError): self.send_and_bind()
        self.assertEqual(self.meta_attempts, 1)
        self.assertEqual(len(self.cal.provider.writes), 1)

    def test_duplicate_booking_does_not_write_or_send_again(self):
        self.assertTrue(self.prepare_reply(self.coordinate()))
        self.send_and_bind()
        replay = self.coordinate()
        self.assertFalse(self.prepare_reply(replay))
        self.assertEqual((len(self.cal.provider.writes), self.meta_attempts), (1, 1))

    def test_two_bookings_same_exact_slot_allow_one_provider_write(self):
        barrier = threading.Barrier(2)
        def worker(booking):
            barrier.wait(timeout=5)
            return self.coordinate(replace(self.cal.intent, booking_id=booking, operation_id='create-' + booking))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, ['booking-a', 'booking-b']))
        self.assertCountEqual([r.state for r in results], ['applied', 'conflict'])
        self.assertEqual(len(self.cal.provider.writes), 1)
        self.assertEqual(sum(self.prepare_reply(r) for r in results), 1)
        self.send_and_bind(); self.assertTrue(self.receipt()['delivery_confirmed'])
        self.assertEqual(self.meta_attempts, 1)

    def test_expiry_during_prewrite_guard_prevents_mutation_and_reply(self):
        def expire(_):
            self.cal.now = self.cal.grant.expires_at - timedelta(seconds=29)
            return True
        outcome = self.coordinate(guard=expire)
        self.assertEqual(outcome.state, 'rejected')
        self.assertFalse(self.prepare_reply(outcome))
        self.assertEqual(len(self.cal.provider.writes), 0)

    def test_denied_confirmation_guard_prevents_mutation(self):
        self.assertEqual(self.coordinate(guard=lambda _: False).state, 'rejected')
        self.assertEqual(len(self.cal.provider.writes), 0)

    def test_provider_lost_ack_reconciles_one_mutation(self):
        self.cal.provider.fail_after = 'POST'
        self.assertTrue(self.prepare_reply(self.coordinate()))
        self.assertEqual(len(self.cal.provider.writes), 1)
        self.send_and_bind(); self.assertTrue(self.receipt()['delivery_confirmed'])

    def test_unreconciled_provider_outcome_never_confirms_or_retries(self):
        self.cal.provider.fail_after = 'POST'
        def transport(request):
            try: return self.cal.provider(request)
            finally:
                if request.method == 'POST': self.cal.provider.fail_before = 'GET'
        outcome = self.coordinate(transport=transport)
        self.assertEqual(outcome.state, 'unknown')
        self.assertFalse(self.prepare_reply(outcome))
        self.assertEqual(self.coordinate().state, 'conflict')
        self.assertEqual((len(self.cal.provider.writes), self.meta_attempts), (1, 0))

    def test_lost_claim_commit_ack_stops_before_provider(self):
        self.fault = ('claim', 'after')
        with self.assertRaises(OSError): self.coordinate()
        self.fault = None
        self.assertEqual(self.coordinate().state, 'conflict')
        self.assertEqual(len(self.cal.provider.calls), 0)

    def test_finalize_commit_failure_blocks_confirmation(self):
        self.fault = ('finalize', 'before')
        outcome = self.coordinate()
        self.fault = None
        self.assertEqual(outcome.state, 'unknown')
        self.assertFalse(self.prepare_reply(outcome))
        self.assertEqual(self.store.read(outcome.booking_id).state, 'claimed')
        self.assertEqual(self.coordinate().state, 'conflict')
        self.assertEqual(len(self.cal.provider.writes), 1)

    def test_lost_finalize_commit_ack_blocks_confirmation(self):
        self.fault = ('finalize', 'after')
        outcome = self.coordinate()
        self.fault = None
        self.assertEqual(outcome.state, 'unknown')
        self.assertFalse(self.prepare_reply(outcome))
        self.assertEqual(self.store.read(outcome.booking_id).state, 'applied')
        self.assertEqual(self.coordinate().state, 'conflict')
        self.assertEqual(self.meta_attempts, 0)

    def test_invalid_signed_receipt_cannot_confirm_bound_reply(self):
        self.prepare_reply(self.coordinate()); self.send_and_bind()
        with self.assertRaises(PermissionError): self.receipt('sha256=' + '0' * 64)
        with self.connect() as conn:
            with conn.cursor() as cur:
                self.assertFalse(ledger.inspect_reply_receipts(cur, clinic_id=self.clinic,
                                                              event_digest=EVENT)['delivery_confirmed'])
        self.assertTrue(self.receipt()['delivery_confirmed'])
