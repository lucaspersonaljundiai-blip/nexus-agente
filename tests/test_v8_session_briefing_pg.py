"""Native briefing persistence against explicitly disposable PostgreSQL only.

Opt in with NEXUS_V7_DISPOSABLE_TEST_DSN; run serially. The native signed V2
questionnaire/booking fixture is reused without creating V7 ancestry. Provider
responses, projection ports and media descriptors are synthetic local fixtures;
there is no Calendar or WhatsApp HTTP. Only v7_disposable is accepted, and the
runtime role must already exist. Setup truncates that disposable schema only.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
import hashlib
import hmac
import json
import unittest
from unittest.mock import patch

from scripts.v8_session_briefing import BriefingDelivery, job_key
from scripts.v8_session_briefing_store import BriefingUnavailable, PgSessionBriefingStore
from scripts.v8_session_protocol import inspect_incoming
from tests import test_v8_booking_origin_pg as ancestry
from tests import test_v8_intake_store as fresh
from tests.test_v8_session_briefing import position_fixture


SESSION = ancestry.SESSION


@unittest.skipUnless(fresh.DSN, 'Disposable PostgreSQL DSN not configured')
class NativeBriefingPgTests(unittest.TestCase):
    connect = ancestry.BookingOriginPgTests.connect
    sql = ancestry.BookingOriginPgTests.sql
    now = ancestry.BookingOriginPgTests.now
    signed = ancestry.BookingOriginPgTests.signed
    input = ancestry.BookingOriginPgTests.input
    prepare = ancestry.BookingOriginPgTests.prepare
    complete = ancestry.BookingOriginPgTests.complete
    verify_complete = ancestry.BookingOriginPgTests.verify_complete
    deliver = ancestry.BookingOriginPgTests.deliver
    action = ancestry.BookingOriginPgTests.action
    book = ancestry.BookingOriginPgTests.book
    close_epoch = ancestry.BookingOriginPgTests.close_epoch
    load = ancestry.BookingOriginPgTests.load
    snapshot_tables = ancestry.BookingOriginPgTests.snapshot_tables

    @classmethod
    def setUpClass(cls):
        import psycopg
        # Inspect the database and existing role before any inherited fixture
        # setup. This suite must never provision a role or use an operational DB.
        with psycopg.connect(fresh.DSN, autocommit=True) as conn:
            if conn.execute('SELECT current_database()').fetchone() != ('v7_disposable',):
                raise RuntimeError('Refusing non-disposable briefing database')
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname='nexus_v6_runtime'").fetchone():
                raise RuntimeError('Disposable runtime role must already exist')
        ancestry.BookingOriginPgTests.setUpClass.__func__(cls)
        with psycopg.connect(fresh.DSN, autocommit=True) as conn:
            conn.execute((fresh.ROOT / 'migrations/v8_session_briefing.sql').read_text())

    def setUp(self):
        ancestry.BookingOriginPgTests.setUp(self)
        self.book()
        self.origin = self.load(now=self.now())
        self.assertIsNotNone(self.origin)
        self.position = position_fixture(self.origin)
        self.authorized = True
        self.queue = self.new_queue()
        self.provider = 'wamid.native.briefing.disposable'

    def new_queue(self, *, runtime=False):
        return PgSessionBriefingStore(lambda: self.connect(runtime),
            clinic_id=self.origin.clinic_id, professional_sender=self.origin.professional_sender,
            phone_id=self.origin.phone_id, digest_key=fresh.KEY,
            origin_loader=lambda sid: self.load(now=self.now()) if sid == SESSION else None,
            # Projection proof itself is tested by the changes suite. This
            # explicit component port allows us to test queue invalidation.
            position_loader=lambda origin: self.position,
            current_authority=lambda: self.authorized, enabled=True, clock=self.now)

    def preview(self, *, claim=False):
        self.assertEqual(self.queue.enqueue_once(SESSION, kind='PREVIEW'), 'PENDING')
        key = job_key(self.origin, self.position, 'PREVIEW')
        job = self.queue.load(key)
        job = self.queue.pin_presentation(job, fresh.presentation(self.now()))
        self.assertIsNotNone(job)
        if claim:
            self.assertTrue(self.queue.claim_once(job))
        return job

    def status(self, state='delivered', *, provider=None, store=True):
        event = dict(id=provider or self.provider, recipient_id=self.origin.professional_sender,
                     status=state, timestamp=str(int(self.now().timestamp())))
        raw = json.dumps(dict(object='whatsapp_business_account', entry=[dict(changes=[dict(
            field='messages', value=dict(messaging_product='whatsapp',
                metadata=dict(phone_number_id=self.origin.phone_id), statuses=[event]))])])).encode()
        signature = 'sha256=' + hmac.new(fresh.SECRET, raw, hashlib.sha256).hexdigest()
        verified = self.verify_status(raw, signature)
        if store:
            self.assertIn(self.session_store.enqueue_raw(SESSION, raw=raw, signature=signature,
                event_digest=verified.event_digest)['status'], ('ENQUEUED', 'ALREADY_ENQUEUED'))
        return raw, signature

    def verify_status(self, raw, signature):
        event = inspect_incoming(raw, signature, app_secret=fresh.SECRET, digest_key=fresh.KEY,
            clinic_id=self.origin.clinic_id, phone_id=self.origin.phone_id,
            sender=self.origin.professional_sender, now=self.now())
        if event['kind'] != 'STATUS':
            raise PermissionError('Signed status required')
        return BriefingDelivery(self.origin.clinic_id, self.origin.professional_sender,
            self.origin.phone_id, event['provider_event_id'], event['event_digest'],
            event['status'], event['timestamp'])

    def receipt(self, raw, signature, *, source=SESSION):
        return self.queue.process_receipt(raw, signature, source_session_id=source,
                                          verify_status=self.verify_status)

    def test_schedule_needs_coverage_preview_is_distinct_and_history_is_unchanged(self):
        before = self.snapshot_tables()
        self.assertEqual(self.queue.eligible_sessions(limit=1), [SESSION])
        self.assertEqual(self.queue.eligible_sessions(limit=1, after_session_id=SESSION), [])
        self.assertEqual(self.queue.enqueue_scheduled(limit=1), ['NOT_SCHEDULED'])
        scheduled = job_key(self.origin, self.position, 'SCHEDULED')
        job = self.queue.load(scheduled)
        self.assertEqual(job.not_before, self.origin.starts_at - timedelta(minutes=10))
        self.assertEqual(job.deadline, self.origin.starts_at)
        self.assertEqual(self.queue.list_ready(now=self.now()), [])
        self.assertEqual(self.queue.activate_schedule_once(scheduled,
            dispatcher_until=job.deadline-timedelta(seconds=1)), 'NO_DISPATCH_WINDOW')
        self.assertEqual(self.queue.activate_schedule_once(scheduled,
            dispatcher_until=job.deadline), 'PENDING')
        preview = self.preview()
        self.assertNotEqual(preview.job_key, scheduled)
        self.assertEqual(self.queue.list_ready(now=self.now()), [preview.job_key])
        self.assertEqual(self.queue.enqueue_once(SESSION, kind='PREVIEW'), 'PENDING')
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_briefings'), [(2,)])
        self.assertEqual(self.snapshot_tables(), before)
        for table in ('nexus_v6_test.runs', 'nexus_v7_test.conversations', 'nexus_v7_test.intake_resumptions'):
            self.assertEqual(self.sql('SELECT count(*) FROM ' + table), [(0,)])

    def test_concurrent_claim_has_one_winner_and_unknown_never_retries(self):
        job = self.preview()
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda _: self.queue.claim_once(job), range(2)))
        self.assertEqual(sorted(claims), [False, True])
        self.assertEqual(self.queue.finish_once(job, outcome='UNKNOWN', provider_id=None), 'UNKNOWN')
        restarted = self.new_queue()
        self.assertFalse(restarted.claim_once(job))
        self.assertEqual(restarted.load(job.job_key).state, 'UNKNOWN')
        self.assertEqual(restarted.finish_once(job, outcome='ACCEPTED', provider_id=self.provider),
                         'OUTCOME_UNCERTAIN_NO_RETRY')
        self.assertEqual(restarted.list_ready(now=self.now()), [])

    def test_lost_commit_ack_keeps_attempt_immutable_after_restart(self):
        job = self.preview()
        transaction = self.queue._tx

        @contextmanager
        def lost_ack():
            with transaction() as cursor:
                yield cursor
            raise ConnectionError('Synthetic acknowledgement loss after committed claim')

        with patch.object(self.queue, '_tx', lost_ack), self.assertRaises(ConnectionError):
            self.queue.claim_once(job)
        restarted = self.new_queue()
        self.assertEqual(restarted.load(job.job_key).state, 'ATTEMPTED')
        self.assertFalse(restarted.claim_once(job))
        for sql in (
            "UPDATE nexus_v7_test.v8_session_briefings SET state='PENDING',attempted_at=NULL WHERE job_key=%s",
            "UPDATE nexus_v7_test.v8_session_briefings SET origin_sha256=repeat('e',64) WHERE job_key=%s",
            "UPDATE nexus_v7_test.v8_session_briefings SET deadline=deadline+interval '1 minute' WHERE job_key=%s",
            "UPDATE nexus_v7_test.v8_session_briefings SET presentation_json='{}'::jsonb WHERE job_key=%s",
            'DELETE FROM nexus_v7_test.v8_session_briefings WHERE job_key=%s',
        ):
            with self.subTest(sql=sql), self.assertRaises(self.psycopg.Error):
                self.sql(sql, (job.job_key,))

    def test_runtime_can_route_but_cannot_create_claim_or_assert_delivery(self):
        job = self.preview(claim=True)
        self.assertEqual(self.queue.finish_once(job, outcome='ACCEPTED', provider_id=self.provider), 'ACCEPTED')
        runtime = self.new_queue(runtime=True)
        self.assertEqual(runtime.receipt_route(self.provider, clinic_id=self.origin.clinic_id,
            recipient=self.origin.professional_sender, phone_id=self.origin.phone_id), SESSION)
        self.assertIsNone(runtime.receipt_route(self.provider, clinic_id='foreign',
            recipient=self.origin.professional_sender, phone_id=self.origin.phone_id))
        for statement in (
            "UPDATE nexus_v7_test.v8_session_briefings SET state='DELIVERED'",
            'DELETE FROM nexus_v7_test.v8_session_briefings',
            "INSERT INTO nexus_v7_test.v8_session_briefings(job_key) VALUES (repeat('e',64))",
            'SELECT * FROM nexus_v7_test.v8_session_briefing_deliveries',
        ):
            with self.subTest(statement=statement), self.assertRaises(self.psycopg.Error):
                self.sql(statement, runtime=True)
        with self.assertRaises(BriefingUnavailable):
            with runtime._tx():
                self.fail('Runtime acquired owner write capability')
        self.assertEqual(self.queue.load(job.job_key).state, 'ACCEPTED')

    def test_signed_early_receipt_reconciles_once_and_read_wins_over_failed(self):
        job = self.preview(claim=True)
        raw, signature = self.status('failed')
        self.assertEqual(self.receipt(raw, signature), 'STATUS_RECORDED_PENDING_MATCH')
        self.assertEqual(self.queue.load(job.job_key).state, 'ATTEMPTED')
        self.assertEqual(self.queue.finish_once(job, outcome='ACCEPTED', provider_id=self.provider), 'FAILED')
        raw, signature = self.status('read')
        self.assertEqual(self.receipt(raw, signature), 'DELIVERED')
        self.assertEqual(self.receipt(raw, signature), 'DELIVERED')
        late_raw, late_signature = self.status('failed')
        self.assertEqual(self.receipt(late_raw, late_signature), 'DELIVERED')
        self.assertEqual(self.queue.load(job.job_key).state, 'DELIVERED')
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_briefing_deliveries '
            "WHERE state='DELIVERED'"), [(1,)])
        for statement in (
            'DELETE FROM nexus_v7_test.v8_session_briefing_deliveries',
            "UPDATE nexus_v7_test.v8_session_briefing_deliveries SET state='FAILED' WHERE state='DELIVERED'",
            "UPDATE nexus_v7_test.v8_session_briefings SET state='FAILED' WHERE job_key=%s",
        ):
            with self.subTest(statement=statement), self.assertRaises(self.psycopg.Error):
                self.sql(statement, (job.job_key,) if '%s' in statement else ())

    def test_unsigned_absent_or_wrong_source_receipt_cannot_mark_accepted_delivered(self):
        job = self.preview(claim=True)
        self.assertEqual(self.queue.finish_once(job, outcome='ACCEPTED', provider_id=self.provider), 'ACCEPTED')
        raw, signature = self.status(store=False)
        self.assertEqual(self.receipt(raw, signature), 'ORIGINAL_INBOX_REQUIRED')
        raw, signature = self.status()
        self.assertEqual(self.receipt(raw + b' ', signature), 'DENIED')
        self.assertEqual(self.receipt(raw, 'sha256=' + '0'*64), 'DENIED')
        self.assertEqual(self.receipt(raw, signature, source='v8s-foreign'), 'ORIGINAL_INBOX_REQUIRED')
        self.assertEqual(self.queue.load(job.job_key).state, 'ACCEPTED')
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_briefing_deliveries'), [(0,)])
        self.assertEqual(self.receipt(raw, signature), 'DELIVERED')

    def test_shared_booking_lock_blocks_competing_feature_and_projection_invalidates_job(self):
        job = self.preview()
        with self.connect() as db:
            db.execute('SELECT pg_advisory_lock(hashtextextended(%s,0))', ('v8-booking:' + self.origin.booking_id,))
            try:
                with self.queue.delivery_lock(job) as acquired:
                    self.assertFalse(acquired)
                self.assertEqual(self.queue.enqueue_once(SESSION, kind='SCHEDULED'), 'OTHER_OPERATION_ACTIVE')
            finally:
                db.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))', ('v8-booking:' + self.origin.booking_id,))
        self.position = replace(self.position, pending_change=True)
        self.assertEqual(self.queue.current_status(job), 'PENDING_CHANGE')
        self.assertFalse(self.queue.claim_once(job))
        self.assertEqual(self.queue.load(job.job_key).state, 'PENDING')
        self.position = replace(self.position, pending_change=False)
        self.assertTrue(self.queue.current_matches(job))
        self.position = replace(self.position, booking_revision=1, state_sha256='d'*64,
            starts_at=self.position.starts_at+timedelta(hours=1),
            ends_at=self.position.ends_at+timedelta(hours=1), etag='new-provider-etag',
            provider_intent_sha256='e'*64)
        self.assertEqual(self.queue.current_status(job), 'CHANGED')
        self.assertFalse(self.queue.claim_once(job))
        self.assertEqual(self.queue.cancel_unattempted(job), 'CANCELLED')
        self.assertEqual(self.queue.enqueue_once(SESSION, kind='PREVIEW'), 'PENDING')
        self.assertNotEqual(job_key(self.origin, self.position, 'PREVIEW'), job.job_key)
        self.assertEqual(self.sql('SELECT booking_revision,state FROM nexus_v7_test.v8_session_briefings '
            'ORDER BY booking_revision'), [(0, 'CANCELLED'), (1, 'PENDING')])

    def test_migration_reapply_preserves_all_rows_and_disabled_queue_does_no_db(self):
        job = self.preview(claim=True)
        self.assertEqual(self.queue.finish_once(job, outcome='UNKNOWN', provider_id=None), 'UNKNOWN')
        before = self.sql('SELECT row_to_json(t)::text FROM nexus_v7_test.v8_session_briefings t')
        history = self.snapshot_tables()
        with self.psycopg.connect(fresh.DSN, autocommit=True) as db:
            self.assertEqual(db.execute('SELECT current_database()').fetchone(), ('v7_disposable',))
            db.execute((fresh.ROOT / 'migrations/v8_session_briefing.sql').read_text())
        self.assertEqual(self.sql('SELECT row_to_json(t)::text FROM nexus_v7_test.v8_session_briefings t'), before)
        self.assertEqual(self.snapshot_tables(), history)
        disabled = PgSessionBriefingStore(connect=lambda: self.fail('OFF must not connect'))
        self.assertEqual(disabled.enqueue_scheduled(), [])
        self.assertEqual(disabled.process_receipt(b'raw', 'signature', source_session_id=SESSION,
            verify_status=lambda *_: self.fail('OFF must not verify')), 'DISABLED')


if __name__ == '__main__':
    unittest.main()
