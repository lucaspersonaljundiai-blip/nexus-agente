"""Dispatcher behavior with a persistent-store test double and fake providers.

These tests do not claim PostgreSQL or WhatsApp integration. The separate SQL
migration must be exercised against a disposable PostgreSQL before deployment.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
from threading import Barrier, Lock, Thread
import unittest

from scripts.v8_solo_briefing import (
    BookingEvidence, BriefingJob, CalendarReadback, PgSoloBriefing,
    VerifiedDelivery, active_runtime_readback, briefing_text, dispatch_once,
)
from scripts.v7_conversation import Conversation, to_dict


class MemoryStore:
    """One shared durable record across dispatcher instances, with atomic claim."""
    def __init__(self, job):
        self.job = job
        self.lock = Lock()
        self.sent_reference = None
        self.completions = 0

    def load(self, kind):
        return self.job if kind == self.job.kind else None

    def claim_once(self, job):
        with self.lock:
            if self.job != job or self.job.state != 'PENDING':
                return False
            self.job = replace(job, state='ATTEMPTED')
            return True

    def expire_once(self, job):
        with self.lock:
            if self.job == job and job.state == 'PENDING':
                self.job = replace(job, state='EXPIRED')

    def finish_once(self, job, outcome, reference):
        with self.lock:
            if self.job.state != 'ATTEMPTED':
                raise ValueError('Attempt required')
            self.completions += 1
            status = {'accepted': 'ACCEPTED', 'rejected': 'FAILED',
                      'cancelled': 'CANCELLED'}.get(outcome, 'UNKNOWN')
            self.sent_reference = reference
            self.job = replace(job, state=status)
            return status


class SoloBriefingTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 19, 15, 50, tzinfo=timezone.utc)
        self.evidence = BookingEvidence(
            'nia-v6-v7-v8-briefing-test', 'clinic', 'a' * 64, 'offer-1',
            'v6-' + 'b' * 64, 'slot-1', 'test-calendar', 'test-event',
            self.now + timedelta(minutes=10),
            (('motive', 'limpeza_ficticia'), ('visit', 'primeira_consulta'),
             ('exams', 'sim'), ('exam_kind', 'radiografia_ficticia')),
        )
        self.job = BriefingJob(self.evidence, 'SCHEDULED', 'PENDING', self.now,
                               self.evidence.starts_at, 'c' * 64)
        self.store = MemoryStore(self.job)
        self.calls = []

    def readback(self, evidence):
        return CalendarReadback(evidence.calendar_id, evidence.event_id,
            evidence.operation_ref, evidence.starts_at, self.now, True)

    def send(self, body):
        self.calls.append(body)
        return 'accepted', 'wamid.briefing-1'

    def dispatch(self, **overrides):
        kwargs = dict(kind='SCHEDULED', notification_authority=lambda job: True,
                      readback=self.readback, send=self.send, clock=lambda: self.now)
        kwargs.update(overrides)
        return dispatch_once(self.store, **kwargs)

    def test_three_clinical_fields_and_preview_are_explicit(self):
        body = briefing_text(self.evidence, 'PREVIEW')
        self.assertIn('Prévia do briefing', body)
        self.assertIn('separada do briefing agendado', body)
        self.assertIn('19/11/2026 às 13:00', body)
        fields = [line for line in body.splitlines() if line.startswith(('Motivo:', 'Tipo:', 'Exames:'))]
        self.assertEqual(fields, ['Motivo: Limpeza', 'Tipo: Primeira consulta',
                                  'Exames: Sim — Radiografia'])
        self.assertNotIn(self.evidence.event_id, body)
        self.assertNotIn(self.evidence.sender_digest, body)
        self.assertNotIn('Prévia', briefing_text(self.evidence, 'SCHEDULED'))

    def test_invalid_or_unreviewed_answers_never_become_patient_text(self):
        for answers in (
            (('motive', 'raw private message'), ('visit', 'retorno'), ('exams', 'nao')),
            (('motive', 'limpeza_ficticia'), ('visit', 'retorno'), ('exams', 'sim')),
            (('motive', 'limpeza_ficticia'), ('visit', 'retorno'), ('exams', 'nao'),
             ('exam_kind', 'radiografia_ficticia')),
        ):
            with self.subTest(answers=answers), self.assertRaises(ValueError):
                briefing_text(replace(self.evidence, answers=answers), 'SCHEDULED')

    def test_no_send_before_ten_minute_window_or_after_start(self):
        self.now -= timedelta(seconds=1)
        self.assertEqual(self.dispatch(), 'NOT_DUE')
        self.assertEqual(self.calls, [])
        self.now = self.job.deadline
        self.assertEqual(self.dispatch(), 'EXPIRED')
        self.assertEqual(self.store.job.state, 'EXPIRED')
        self.assertEqual(self.calls, [])

    def test_absent_dispatcher_remains_explicitly_not_scheduled(self):
        self.store.job = replace(self.job, state='NOT_SCHEDULED')
        self.assertEqual(self.dispatch(), 'NOT_SCHEDULED')
        self.assertEqual(self.calls, [])

    def test_preview_does_not_complete_the_scheduled_obligation(self):
        preview = replace(self.job, kind='PREVIEW')
        preview_store = MemoryStore(preview)
        result = dispatch_once(preview_store, kind='PREVIEW',
            notification_authority=lambda job: True, readback=self.readback,
            send=self.send, clock=lambda: self.now)
        self.assertEqual(result, 'ACCEPTED_NOT_DELIVERED')
        self.assertIn('Prévia', self.calls[0])
        self.assertEqual(self.store.job.state, 'PENDING')
        self.assertEqual(preview_store.job.state, 'ACCEPTED')

    def test_revocation_cancelled_event_or_foreign_readback_never_sends(self):
        self.assertEqual(self.dispatch(notification_authority=lambda job: False),
                         'NO_NOTIFICATION_AUTHORITY')
        for changed in (dict(confirmed=False), dict(event_id='foreign'),
                        dict(operation_ref='foreign'), dict(calendar_id='foreign'),
                        dict(starts_at=self.evidence.starts_at + timedelta(minutes=30)),
                        dict(observed_at=self.now - timedelta(seconds=6)),
                        dict(observed_at=self.now + timedelta(seconds=1))):
            proof = replace(self.readback(self.evidence), **changed)
            self.assertEqual(self.dispatch(readback=lambda evidence: proof), 'READBACK_UNVERIFIED')
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.job.state, 'PENDING')

    def test_accepted_is_not_delivered_and_restart_cannot_send_again(self):
        self.assertEqual(self.dispatch(), 'ACCEPTED_NOT_DELIVERED')
        self.assertEqual(self.store.job.state, 'ACCEPTED')
        self.assertEqual(self.dispatch(), 'ACCEPTED_NOT_DELIVERED')
        self.assertEqual(len(self.calls), 1)

    def test_timeout_after_send_is_unknown_and_blocks_retry(self):
        def timeout(body):
            self.calls.append(body)
            raise TimeoutError('Uncertain provider result')
        self.assertEqual(self.dispatch(send=timeout), 'UNKNOWN')
        self.assertEqual(self.dispatch(), 'UNKNOWN')
        self.assertEqual(len(self.calls), 1)

    def test_lost_claim_ack_never_calls_provider_or_retries(self):
        original = self.store.claim_once
        def lost_ack(job):
            original(job)
            raise ConnectionError('Commit acknowledgement lost')
        self.store.claim_once = lost_ack
        self.assertEqual(self.dispatch(), 'CLAIM_UNCERTAIN_NO_SEND')
        self.assertEqual(self.store.job.state, 'ATTEMPTED')
        self.assertEqual(self.dispatch(), 'ATTEMPTED')
        self.assertEqual(self.calls, [])

    def test_authority_revoked_after_claim_does_not_send(self):
        authority = lambda job: self.store.job.state != 'ATTEMPTED'
        self.assertEqual(self.dispatch(notification_authority=authority), 'CANCELLED_NO_SEND')
        self.assertEqual(self.store.job.state, 'CANCELLED')
        self.assertEqual(self.calls, [])

    def test_concurrent_dispatchers_claim_one_attempt(self):
        barrier = Barrier(2)
        outcomes = []
        def readback(evidence):
            barrier.wait(timeout=2)
            return self.readback(evidence)
        def dispatch():
            outcomes.append(self.dispatch(readback=readback))
        threads = [Thread(target=dispatch) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertCountEqual(outcomes, ['ACCEPTED_NOT_DELIVERED', 'HELD_OR_ALREADY_CLAIMED'])
        self.assertEqual(len(self.calls), 1)


_DSN = os.environ.get('NEXUS_V7_DISPOSABLE_TEST_DSN')
_ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(_DSN, 'Disposable PostgreSQL DSN not configured')
class PgSoloBriefingTests(unittest.TestCase):
    """Actual PostgreSQL role/DDL/idempotency; exact disposable DB only."""
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        with psycopg.connect(_DSN, autocommit=True) as db:
            if db.execute('SELECT current_database()').fetchone() != ('v7_disposable',):
                raise RuntimeError('Refusing non-disposable database')
            if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='nexus_v6_runtime'").fetchone():
                db.execute('CREATE ROLE nexus_v6_runtime NOLOGIN')
            for filename in ('v6_independent_test_schema.sql', 'v7_conversation.sql',
                             'v8_solo_medical_approval.sql', 'v8_solo_briefing.sql'):
                db.execute((_ROOT/'migrations'/filename).read_text())
            # The production upgrade has an owner/run gate and is never invoked
            # here. These exact disposable schemas simply need the receipt enum.
            db.execute('ALTER TABLE nexus_v6_test.outbound_attempts '
                       'DROP CONSTRAINT IF EXISTS outbound_attempts_menu_kind_check')
            db.execute("ALTER TABLE nexus_v6_test.outbound_attempts ADD CONSTRAINT "
                       "outbound_attempts_menu_kind_check CHECK (menu_kind IN ('SLOT','CONFIRM','RECEIPT'))")
            db.execute('GRANT USAGE ON SCHEMA nexus_v6_test TO nexus_v6_runtime')
            db.execute('GRANT EXECUTE ON FUNCTION nexus_v6_test.locked_run_state(TEXT) TO nexus_v6_runtime')
            db.execute('GRANT SELECT ON nexus_v6_test.runs,nexus_v6_test.bookings,'
                       'nexus_v6_test.offers,nexus_v6_test.outbound_attempts TO nexus_v6_runtime')

    def sql(self, query, args=()):
        with self.psycopg.connect(_DSN, autocommit=True) as db:
            cursor = db.execute(query, args)
            return cursor.fetchall() if cursor.description else []

    def connect(self):
        db = self.psycopg.connect(_DSN, autocommit=False,
                                 options='-c statement_timeout=5000 -c lock_timeout=2000')
        db.execute('SET ROLE nexus_v6_runtime')
        db.commit()
        return db

    def setUp(self):
        self.sql('TRUNCATE nexus_v6_test.runs CASCADE')
        self.binding = ('nia-v6-v7-v8-briefing-disposable', 'clinic', 'a'*64, 'offer-1')
        self.starts = datetime.now(timezone.utc) + timedelta(minutes=5)
        self.operation = 'v6-' + hashlib.sha256('\0'.join((*self.binding, 'slot-1')).encode()).hexdigest()
        self.sql("""INSERT INTO nexus_v6_test.runs
            (run_id,clinic_id,calendar_id,opens_at,closes_at,authority_until,
             fence_state,relay_enabled,consent_current,calendar_exclusive)
            VALUES (%s,%s,'test-calendar',clock_timestamp()-interval '1 minute',
                    clock_timestamp()+interval '19 minutes',clock_timestamp()+interval '20 minutes',
                    'RUNNING',TRUE,TRUE,TRUE)""", self.binding[:2])
        self.sql("""INSERT INTO nexus_v6_test.offers
            (run_id,clinic_id,sender_digest,offer_ref,expires_at,options_json,state,
             selected_slot,selection_event_digest,confirmation_event_digest)
            VALUES (%s,%s,%s,%s,clock_timestamp()+interval '4 minutes',%s::jsonb,
                    'CONFIRMED','slot-1',%s,%s)""",
            (*self.binding, json.dumps([['slot-1', self.starts.isoformat()]]), 'b'*64, 'c'*64))
        state = Conversation(stage='ready', answers=(('motive','limpeza_ficticia'),
                            ('visit','retorno'),('exams','nao')))
        self.sql('INSERT INTO nexus_v7_test.conversations '
                 '(run_id,clinic_id,sender_digest,state_json) VALUES (%s,%s,%s,%s::jsonb)',
                 (*self.binding[:3], json.dumps(to_dict(state))))
        self.sql('INSERT INTO nexus_v7_test.medical_approvals '
                 '(run_id,clinic_id,sender_digest,offer_ref,selected_slot,confirmation_event_digest) '
                 "VALUES (%s,%s,%s,%s,'slot-1',%s)", (*self.binding, 'c'*64))
        self.sql('INSERT INTO nexus_v6_test.bookings '
                 '(run_id,clinic_id,calendar_id,operation_ref,slot_id,state,event_id) '
                 "VALUES (%s,%s,'test-calendar',%s,'slot-1','CONFIRMED','test-event')",
                 (*self.binding[:2], self.operation))
        self.sql('INSERT INTO nexus_v6_test.outbound_attempts '
                 '(run_id,clinic_id,sender_digest,offer_ref,message_ref,menu_kind,payload_digest,state,provider_digest) '
                 "VALUES (%s,%s,%s,%s,'receipt-1','RECEIPT',%s,'ACCEPTED',%s)",
                 (*self.binding, 'd'*64, 'e'*64))
        self.store = PgSoloBriefing(self.connect, run_id=self.binding[0], clinic_id=self.binding[1],
            sender_digest=self.binding[2], offer_ref=self.binding[3], digest_key=b'k'*32)

    def readback(self, evidence):
        return CalendarReadback(evidence.calendar_id,evidence.event_id,evidence.operation_ref,
                                evidence.starts_at,datetime.now(timezone.utc),True)

    def test_default_is_durable_not_scheduled_and_preview_is_separate(self):
        self.assertEqual(self.store.enqueue_once(), 'NOT_SCHEDULED')
        scheduled = self.store.load('SCHEDULED')
        self.assertEqual(scheduled.not_before, self.starts-timedelta(minutes=10))
        self.assertEqual(self.store.enqueue_once(kind='PREVIEW'), 'PENDING')
        self.assertEqual(self.store.enqueue_once(kind='PREVIEW'), 'PENDING')
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.solo_briefings'), [(2,)])
        self.assertEqual(self.store.load('SCHEDULED').state, 'NOT_SCHEDULED')

    def test_missing_or_foreign_booking_proof_cannot_enqueue(self):
        self.sql("UPDATE nexus_v6_test.bookings SET operation_ref='foreign'")
        self.assertEqual(self.store.enqueue_once(), 'BOOKING_NOT_VERIFIED')
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.solo_briefings'), [(0,)])

    def test_medical_approval_is_required_even_with_confirmed_booking(self):
        self.sql('DELETE FROM nexus_v7_test.medical_approvals')
        self.assertEqual(self.store.enqueue_once(), 'BOOKING_NOT_VERIFIED')

    def test_closed_booking_can_notify_without_reopening_create(self):
        self.assertEqual(self.store.enqueue_once(), 'NOT_SCHEDULED')
        self.assertEqual(self.store.activate_schedule_once(dispatcher_until=self.starts), 'PENDING')
        self.sql("UPDATE nexus_v6_test.runs SET fence_state='CLOSED',relay_enabled=FALSE")
        sent = []
        result = dispatch_once(self.store, kind='SCHEDULED', notification_authority=lambda job: True,
            readback=self.readback, send=lambda body: (sent.append(body) or 'accepted', 'wamid.test-1'))
        self.assertEqual(result, 'ACCEPTED_NOT_DELIVERED')
        self.assertEqual(len(sent), 1)
        self.assertEqual(self.sql('SELECT fence_state,relay_enabled FROM nexus_v6_test.runs'), [('CLOSED',False)])
        self.assertEqual(self.store.record_delivery(raw=b'signed',signature='verified',
            verify_status=lambda raw, signature: VerifiedDelivery('wamid.foreign',self.binding[2],'delivered')),
            'STATUS_RECORDED_PENDING_MATCH')
        self.assertEqual(self.store.record_delivery(raw=b'signed',signature='verified',
            verify_status=lambda raw, signature: VerifiedDelivery('wamid.test-1',self.binding[2],'delivered')),
            'DELIVERED')
        self.assertEqual(self.store.load('SCHEDULED').state, 'DELIVERED')

    def test_attempt_survives_connection_restart_and_cannot_be_reclaimed(self):
        self.store.enqueue_once(kind='PREVIEW')
        job = self.store.load('PREVIEW')
        self.assertTrue(self.store.claim_once(job))
        restarted = PgSoloBriefing(self.connect, run_id=self.binding[0], clinic_id=self.binding[1],
            sender_digest=self.binding[2], offer_ref=self.binding[3], digest_key=b'k'*32)
        self.assertEqual(restarted.load('PREVIEW').state, 'ATTEMPTED')
        self.assertFalse(restarted.claim_once(job))

    def test_verified_delivery_arriving_before_finish_is_retained_and_reconciled(self):
        self.store.enqueue_once(kind='PREVIEW')
        job = self.store.load('PREVIEW')
        self.assertTrue(self.store.claim_once(job))
        self.assertEqual(self.store.record_delivery(raw=b'signed',signature='verified',
            verify_status=lambda raw, signature: VerifiedDelivery('wamid.early',self.binding[2],'delivered')),
            'STATUS_RECORDED_PENDING_MATCH')
        # A delivery callback alone never resets or resends an attempted job.
        self.assertEqual(self.store.load('PREVIEW').state, 'ATTEMPTED')
        self.assertEqual(self.store.finish_once(job, 'accepted', 'wamid.early'), 'DELIVERED')
        self.assertEqual(self.store.load('PREVIEW').state, 'DELIVERED')

    def test_verified_foreign_delivery_cannot_confirm_an_unknown_attempt(self):
        self.store.enqueue_once(kind='PREVIEW')
        job = self.store.load('PREVIEW')
        self.assertTrue(self.store.claim_once(job))
        self.store.record_delivery(raw=b'signed',signature='verified',
            verify_status=lambda raw, signature: VerifiedDelivery('wamid.other',self.binding[2],'delivered'))
        self.assertEqual(self.store.finish_once(job,'unknown',None), 'UNKNOWN')
        self.assertEqual(self.store.load('PREVIEW').state,'UNKNOWN')
        self.assertFalse(self.store.claim_once(job))

    def test_one_provider_message_cannot_confirm_preview_and_scheduled_briefing(self):
        self.store.enqueue_once(kind='PREVIEW')
        self.store.enqueue_once(kind='SCHEDULED', dispatcher_until=self.starts)
        preview, scheduled = self.store.load('PREVIEW'), self.store.load('SCHEDULED')
        self.assertTrue(self.store.claim_once(preview))
        self.assertEqual(self.store.finish_once(preview,'accepted','wamid.unique'), 'ACCEPTED')
        self.assertTrue(self.store.claim_once(scheduled))
        with self.assertRaises(self.psycopg.errors.UniqueViolation):
            self.store.finish_once(scheduled,'accepted','wamid.unique')
        self.assertEqual(self.store.load('SCHEDULED').state,'ATTEMPTED')
        self.assertFalse(self.store.claim_once(scheduled))
        self.assertEqual(self.store.record_delivery(raw=b'signed',signature='verified',
            verify_status=lambda raw, signature: VerifiedDelivery('wamid.unique',self.binding[2],'delivered')),
            'DELIVERED')
        self.assertEqual(self.store.load('PREVIEW').state,'DELIVERED')
        self.assertEqual(self.store.load('SCHEDULED').state,'ATTEMPTED')


if __name__ == '__main__':
    unittest.main()
