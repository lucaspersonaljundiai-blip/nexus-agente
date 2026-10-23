"""Real PostgreSQL composition with published sender/webhook; fake providers.

Trusted Calendar grant, patient confirmation and queued outbound event are
fixtures. No initial patient message, real OAuth or external provider is tested.
Only the owned local VM runner may supply the database; no DSN is accepted here.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import hashlib
import hmac
from io import BytesIO
import json
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

import test_calendar_write_candidate as calendar
from trinity_booking_boundary import coordinate_booking, may_confirm_patient
from trinity_calendar_adapter import CandidateWriterAdapter
from trinity_pg_booking_store import PostgresBookingStore
from nexus_adaptacao import family_pilot_receipts as ledger
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao.family_pilot_send_once import send_prepared_reply_once
from nexus_adaptacao.meta_webhook_wsgi import application

RECIPIENT = '5511000000001'
PHONE = '1368227223044885'
KEY = b'fictional-composition-digest-key-123456789'
SECRET = b'fictional-composition-app-secret-123456'
EVENT = 'b' * 64
PROVIDER = 'wamid.COMPOSITION_FIXTURE'
CASE_COUNT = 13


class Cursor:
    def __init__(self, connection):
        self.connection = connection
        self.cur = connection.db.cursor()
    def __enter__(self): return self
    def __exit__(self, *args): self.cur.close()
    def execute(self, sql, args=()):
        if 'INSERT INTO trinity_test_booking_claim' in sql: self.connection.phase = 'claim'
        if 'UPDATE trinity_test_booking_claim' in sql: self.connection.phase = 'finalize'
        if 'INSERT INTO nexus_family_reply_receipts' in sql: self.connection.phase = 'receipt'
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
        self.db = owner.database.open()
        self.db.execute('SET LOCAL search_path TO ' + owner.schema)
    def __enter__(self): return self
    def cursor(self): return Cursor(self)
    def commit(self):
        if self.owner.fault == (self.phase, 'before'):
            raise OSError('synthetic commit failure')
        self.db.commit()
        if self.owner.fault == (self.phase, 'after'):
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
        self.schema = 'morpheus_receipt_' + uuid.uuid4().hex
        with self.database.open() as db:
            db.execute('CREATE SCHEMA ' + self.schema)
        self.addCleanup(self.drop_schema)
        self.fault = None
        self.meta_attempts = 0
        self.connect_calls = 0
        self.clinic = self.cal.intent.clinic_id
        self.contact = hmac.new(KEY, ('family_contact\0' + self.clinic + '\0' + RECIPIENT).encode(), hashlib.sha256).hexdigest()
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute((Path(__file__).resolve().parents[1] / 'sql/trinity_test_booking_claim.sql').read_text())
                cur.execute(pilot._EVENTS_SQL)
                cur.execute('''CREATE TABLE nexus_family_pilot_contacts (
                    clinic_id TEXT, contact_digest TEXT, consent_confirmed BOOLEAN, role TEXT,
                    PRIMARY KEY(clinic_id,contact_digest))''')
                ledger.install_schema(cur)
                cur.execute('INSERT INTO nexus_family_pilot_contacts VALUES (%s,%s,TRUE,%s)',
                            (self.clinic, self.contact, 'PAI'))
        self.store = PostgresBookingStore(self.connect, self.clinic)

    def drop_schema(self):
        with self.database.open() as db:
            db.execute('DROP SCHEMA ' + self.schema + ' CASCADE')

    def connect(self, *args, **kwargs):
        if args and args != ('postgresql://fixture.invalid/unused',):
            raise AssertionError('Unexpected connection request')
        self.connect_calls += 1
        return Connection(self)

    def coordinate(self, intent=None, guard=None, transport=None):
        intent = intent or self.cal.intent
        def provider(request):
            if request.method == 'POST':
                # A separate real PG connection must see the claim before HTTP.
                self.assertEqual(self.store.read(intent.booking_id).state, 'claimed')
            return self.cal.provider(request)
        writer = CandidateWriterAdapter(self.cal.candidate(guard=guard,
            transport=transport or provider), intent)
        return coordinate_booking(intent.booking_id, 'fixture-slot', self.store, writer)

    def prepare_reply(self, outcome):
        if not may_confirm_patient(outcome): return False
        self.assertEqual(self.store.read(outcome.booking_id).state, 'applied')
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute('''INSERT INTO nexus_family_pilot_events
                    (clinic_id,event_digest,sender_digest,reply_text,delivery_state)
                    VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                    (self.clinic, EVENT, self.contact, 'Confirmacao ficticia', 'queued'))
        return True

    def env(self):
        return {'NEXUS_META_PROBE_ENABLED': '1', 'NEXUS_META_APP_SECRET': SECRET.decode(),
            'NEXUS_META_CLINIC_PHONE_IDS_JSON': json.dumps({self.clinic: PHONE}),
            'NEXUS_META_FAMILY_PILOT_ENABLED': '1', 'NEXUS_META_FAMILY_PILOT_SEND_ENABLED': '1',
            'NEXUS_META_FAMILY_SEND_APPROVED': '1', 'NEXUS_FAMILY_SEND_ALLOWED_ROLE': 'PAI',
            'NEXUS_META_TEST_PHONE_NUMBER_ID': PHONE, 'NEXUS_META_EVENT_DIGEST_KEY': KEY.decode(),
            'NEXUS_META_ACCESS_TOKEN': 'fictional-token-never-real-' + 'x' * 32,
            'NEXUS_META_GRAPH_VERSION': 'v24.0', 'NEXUS_META_POSTGRES_DSN': 'postgresql://fixture.invalid/unused'}

    def send_and_bind(self):
        owner = self
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, count):
                return json.dumps({'messaging_product': 'whatsapp',
                    'contacts': [{'input': RECIPIENT, 'wa_id': RECIPIENT}],
                    'messages': [{'id': PROVIDER}]}).encode()
        def open_request(request, timeout):
            with owner.connect() as conn:
                with conn.cursor() as cur:
                    cur.execute('SELECT delivery_state FROM nexus_family_pilot_events WHERE event_digest=%s', (EVENT,))
                    self.assertEqual(cur.fetchone(), ('attempted',))
            self.meta_attempts += 1
            self.assertEqual(json.loads(request.data)['to'], RECIPIENT)
            return Response()
        with patch.dict('sys.modules', {'psycopg': SimpleNamespace(connect=self.connect)}), \
                patch('urllib.request.build_opener', return_value=SimpleNamespace(open=open_request)):
            result = send_prepared_reply_once(self.env(), clinic_id=self.clinic,
                sender=RECIPIENT, event_digest=EVENT)
        self.assertTrue(result['meta_accepted'])
        self.assertTrue(result['receipt_link_persisted'])
        return result

    def receipt(self, signature=None):
        raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [{
            'field': 'messages', 'value': {'messaging_product': 'whatsapp',
            'metadata': {'phone_number_id': PHONE}, 'statuses': [{'id': PROVIDER,
            'recipient_id': RECIPIENT, 'status': 'delivered'}]}}]}]}).encode()
        sig = signature or 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        env = {'REQUEST_METHOD': 'POST', 'PATH_INFO': '/webhooks/whatsapp', 'QUERY_STRING': '',
            'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(raw)),
            'wsgi.input': BytesIO(raw), 'HTTP_X_HUB_SIGNATURE_256': sig}
        captured = {}
        with patch.dict('sys.modules', {'psycopg': SimpleNamespace(connect=self.connect)}), \
                patch.dict('os.environ', self.env(), clear=True):
            b''.join(application(env, lambda status, headers: captured.update(status=status)))
        if captured['status'] == '403 Forbidden': raise PermissionError('Rejected signature')
        if captured['status'] == '503 Service Unavailable': raise OSError('Persistence unacknowledged')
        self.assertEqual(captured['status'], '200 OK')
        with self.connect() as conn:
            return ledger.inspect_reply_receipts(conn.cursor(), clinic_id=self.clinic, event_digest=EVENT)

    def test_receipt_before_reply_reconciles_in_published_sender(self):
        self.assertTrue(self.prepare_reply(self.coordinate()))
        self.assertFalse(self.receipt()['delivery_confirmed'])
        self.assertTrue(self.send_and_bind()['delivery_confirmed'])
        self.assertTrue(self.receipt()['delivery_confirmed'])
        self.assertEqual(self.meta_attempts, 1)

    def test_receipt_commit_failure_returns_503_then_replay_reconciles(self):
        self.prepare_reply(self.coordinate()); self.send_and_bind()
        self.fault = ('receipt', 'before')
        with self.assertRaises(OSError): self.receipt()
        self.fault = None
        with self.connect() as conn:
            self.assertFalse(ledger.inspect_reply_receipts(conn.cursor(), clinic_id=self.clinic,
                                                          event_digest=EVENT)['delivery_confirmed'])
        self.assertTrue(self.receipt()['delivery_confirmed'])
        self.assertEqual(self.meta_attempts, 1)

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


def composition_suite(database):
    CompositionTests.database = database
    return unittest.defaultTestLoader.loadTestsFromTestCase(CompositionTests)
