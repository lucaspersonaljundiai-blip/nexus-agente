"""Native briefing behavior using signed origin fixtures and synthetic ports."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
import unittest

from scripts.v8_booking_origin import load_booking_origin
from scripts.v8_session_briefing import (
    BookingPosition, BriefingDelivery, BriefingJob, BriefingMessage, BriefingReadback,
    SessionBriefingCoordinator, briefing_text, build_briefing_message, job_key,
    original_professional_permit, permit_valid, validate_briefing_message, valid_position,
)
from scripts.v8_session_briefing_store import PgSessionBriefingStore
from scripts.v8_session_image import IMAGE_SHA
from tests.test_v8_booking_origin import historical_fixture, KEY, SECRET, at


def origin_fixture():
    store, _ = historical_fixture()
    value = load_booking_origin(store, 'v8s-origin-unit-test', app_secret=SECRET,
                                digest_key=KEY, now=at(400), enabled=True)
    assert value is not None
    return value


def position_fixture(origin):
    return BookingPosition(origin.origin_sha256, 0, origin.starts_at, origin.ends_at,
                           True, False, 'a' * 64)


def job_fixture(origin, position=None, *, kind='SCHEDULED', now=None):
    position = position or position_fixture(origin)
    now = now or origin.starts_at - timedelta(minutes=9)
    due = now if kind == 'PREVIEW' else position.starts_at - timedelta(minutes=10)
    deadline = min(position.starts_at, now + timedelta(minutes=5)) if kind == 'PREVIEW' else position.starts_at
    return BriefingJob(job_key(origin, position, kind), origin, position, kind, 'PENDING',
                       due, deadline, 'b' * 64)


class MemoryQueue:
    """Only a port fixture: production durability is covered separately by PG."""
    def __init__(self, job):
        self.jobs, self.positions = {job.job_key: job}, {job.origin.session_id: job.position}
        self.claims, self.finishes, self.reads = 0, 0, 0
        self.lock_available, self.lose_claim_ack = True, False

    def load(self, key):
        self.reads += 1
        return self.jobs.get(key)

    def list_ready(self, *, now, limit):
        return [j.job_key for j in self.jobs.values() if j.state == 'PENDING' and j.not_before <= now][:limit]

    @contextmanager
    def delivery_lock(self, job):
        yield self.lock_available

    def current_status(self, job):
        current = self.positions.get(job.origin.session_id)
        if current is None or not current.active or current.booking_revision != job.position.booking_revision:
            return 'CHANGED'
        if current.pending_change:
            return 'PENDING_CHANGE'
        return 'CURRENT' if current == job.position else 'CHANGED'

    def current_matches(self, job):
        return self.current_status(job) == 'CURRENT'

    def pin_presentation(self, job, descriptor):
        current = self.jobs[job.job_key]
        if current.presentation is not None and current.presentation != descriptor:
            return None
        value = replace(current, presentation=deepcopy(descriptor))
        self.jobs[job.job_key] = value
        return value

    def claim_once(self, job):
        current = self.jobs[job.job_key]
        if current.state != 'PENDING' or not self.current_matches(job):
            return False
        self.jobs[job.job_key] = replace(current, state='ATTEMPTED')
        self.claims += 1
        if self.lose_claim_ack:
            raise ConnectionError('synthetic lost acknowledgement')
        return True

    def before_post(self, job):
        return self.jobs[job.job_key].state == 'ATTEMPTED' and self.current_matches(job)

    def finish_once(self, job, *, outcome, provider_id):
        if self.jobs[job.job_key].state != 'ATTEMPTED':
            return 'OUTCOME_UNCERTAIN_NO_RETRY'
        state = ('ACCEPTED' if outcome == 'ACCEPTED' and provider_id == 'wamid.briefing-fixture'
                 else 'FAILED' if outcome == 'REJECTED' else 'CANCELLED' if outcome == 'CANCELLED'
                 else 'UNKNOWN')
        self.jobs[job.job_key] = replace(self.jobs[job.job_key], state=state)
        self.finishes += 1
        return state

    def cancel_unattempted(self, job):
        self.jobs[job.job_key] = replace(self.jobs[job.job_key], state='CANCELLED')

    def expire_once(self, job):
        self.jobs[job.job_key] = replace(self.jobs[job.job_key], state='EXPIRED')


class NativeBriefingTests(unittest.TestCase):
    def setUp(self):
        self.origin = origin_fixture()
        self.now = self.origin.starts_at - timedelta(minutes=9)
        self.job = job_fixture(self.origin, now=self.now)
        self.queue = MemoryQueue(self.job)
        self.authorized = True
        self.gets, self.posts, self.sends, self.media_calls = [], [], [], []
        self.after_media = lambda: None
        self.delivery_outcome = SimpleNamespace(state='ACCEPTED', provider_id='wamid.briefing-fixture')
        self.proof_changes = {}
        self.descriptor = dict(version=1, asset_sha256=IMAGE_SHA, media_id='123456789012345',
            expires_at=(self.now + timedelta(hours=1)).isoformat(timespec='microseconds').replace('+00:00', 'Z'))

    def authority(self, job, now):
        return original_professional_permit(job, authority_until=job.deadline, now=now) if self.authorized else None

    def resolve(self):
        self.media_calls.append('resolve')
        return deepcopy(self.descriptor)

    def readback(self, origin, position):
        self.gets.append((origin.booking_id, position.booking_revision))
        proof = BriefingReadback(origin.origin_sha256, position.booking_revision,
            origin.calendar_id, origin.event_id, origin.booking_id, position.starts_at,
            position.ends_at, self.now, True, position.etag)
        return replace(proof, **self.proof_changes)

    def send(self, message, *, not_after, before_post):
        self.sends.append(message)
        validate_briefing_message(message, recipient=self.origin.professional_sender, phone_id=self.origin.phone_id)
        self.after_media()
        if not before_post() or self.now >= not_after:
            return SimpleNamespace(state='REJECTED', provider_id=None)
        self.posts.append(message.payload)
        if isinstance(self.delivery_outcome, BaseException):
            raise self.delivery_outcome
        return self.delivery_outcome

    def coordinator(self, **overrides):
        ports = dict(notification_authority=self.authority, readback=self.readback,
            image_authority=SimpleNamespace(resolve=self.resolve), send=self.send,
            clock=lambda: self.now, enabled=True)
        ports.update(overrides)
        return SessionBriefingCoordinator(self.queue, **ports)

    def test_default_off_performs_no_io_even_when_ports_raise(self):
        def forbidden(*args, **kwargs): self.fail('Disabled path must have no side effects')
        worker = SessionBriefingCoordinator(notification_authority=forbidden, readback=forbidden, send=forbidden)
        self.assertEqual(worker.run_once(), {'status': 'DISABLED', 'results': []})
        self.assertEqual(worker.dispatch('ignored'), 'DISABLED')
        store = PgSessionBriefingStore(connect=forbidden, origin_loader=forbidden, position_loader=forbidden)
        self.assertEqual(store.enqueue_scheduled(), [])
        self.assertEqual(store.eligible_sessions(), [])
        self.assertEqual(store.enqueue_once('irrelevant'), 'DISABLED')
        self.assertIsNone(store.load('a' * 64))
        self.assertEqual(store.list_ready(now=self.now), [])
        self.assertIsNone(store.receipt_route('wamid.fixture', clinic_id='a', recipient='b', phone_id='c'))

    def test_caption_has_three_controlled_fields_and_approved_nia_image(self):
        result = self.coordinator().dispatch(self.job.job_key)
        self.assertEqual(result, 'ACCEPTED_NOT_DELIVERED')
        self.assertEqual(len(self.posts), 1)
        payload = self.posts[0]
        self.assertEqual(payload['type'], 'image')
        self.assertEqual(payload['image']['id'], self.descriptor['media_id'])
        text = payload['image']['caption']
        self.assertIn('Clínica fictícia Lucas — Odontologia', text)
        self.assertIn('20/11/2026 às 13:00', text)
        self.assertEqual(sum(line.startswith(('Motivo:', 'Tipo:', 'Exames:')) for line in text.splitlines()), 3)
        self.assertIn('Exames: Sim — Radiografia', text)
        self.assertNotIn(self.origin.patient_sender, text)
        self.assertLessEqual(len(text), 1024)

    def test_transport_validation_rebuilds_payload_and_rejects_recipient_media_or_caption_changes(self):
        attempted = replace(self.job, state='ATTEMPTED', presentation=self.descriptor)
        message = build_briefing_message(attempted)
        for key, value in (('to', '5511000000000'), ('type', 'text'), ('image', {'id': '9', 'caption': 'forged'})):
            tampered = replace(message, payload={**message.payload, key: value})
            with self.subTest(field=key), self.assertRaises(ValueError):
                validate_briefing_message(tampered, recipient=self.origin.professional_sender, phone_id=self.origin.phone_id)
        with self.assertRaises(ValueError):
            validate_briefing_message(message, recipient=self.origin.professional_sender, phone_id='wrong')
        with self.assertRaises(ValueError):
            build_briefing_message(replace(attempted, state='PENDING'))

    def test_preview_and_scheduled_are_separate_identities_and_meanings(self):
        preview = job_fixture(self.origin, kind='PREVIEW', now=self.now)
        self.assertNotEqual(preview.job_key, self.job.job_key)
        self.assertEqual(self.job.not_before, self.origin.starts_at - timedelta(minutes=10))
        self.assertEqual(preview.not_before, self.now)
        self.assertIn('Esta prévia é separada', briefing_text(self.origin, 'PREVIEW', preview.position))
        self.assertNotIn('Esta prévia', briefing_text(self.origin, 'SCHEDULED', self.job.position))

    def test_not_due_or_expired_never_reads_calendar_or_sends(self):
        self.now = self.job.not_before - timedelta(seconds=1)
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'NOT_DUE')
        self.now = self.job.deadline
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'EXPIRED')
        self.assertEqual((self.gets, self.posts, self.queue.claims), ([], [], 0))

    def test_calendar_must_match_current_owner_revision_interval_status_and_freshness(self):
        changes = [dict(confirmed=False), dict(event_id='different'), dict(calendar_id='different'),
            dict(booking_id='different'), dict(booking_revision=1), dict(booking_revision=False),
            dict(origin_sha256='c'*64),
            dict(ends_at=self.origin.ends_at + timedelta(minutes=30)),
            dict(starts_at=self.origin.starts_at + timedelta(minutes=30)),
            dict(observed_at=self.now + timedelta(seconds=1)),
            dict(observed_at=self.now - timedelta(seconds=5))]
        for altered in changes:
            with self.subTest(altered=tuple(altered)):
                self.proof_changes = altered
                self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'READBACK_UNVERIFIED')
        self.assertEqual((self.queue.claims, self.posts), (0, []))

    def test_etag_changed_after_successful_reschedule_is_not_accepted(self):
        position = replace(self.job.position, booking_revision=1,
            starts_at=self.origin.starts_at+timedelta(hours=1), ends_at=self.origin.ends_at+timedelta(hours=1),
            state_sha256='d'*64, etag='new-etag', provider_intent_sha256='e'*64)
        self.now = position.starts_at - timedelta(minutes=9)
        self.job = job_fixture(self.origin, position, now=self.now)
        self.queue = MemoryQueue(self.job)
        self.proof_changes = {'etag': 'changed-outside-nexus'}
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'READBACK_UNVERIFIED')
        self.assertEqual(self.queue.claims, 0)

    def test_patient_window_cannot_replace_professional_window(self):
        own = self.authority(self.job, self.now)
        self.assertTrue(permit_valid(self.job, own, self.now))
        self.assertFalse(permit_valid(self.job, replace(own, booking_revision=False), self.now))
        alleged = replace(own, professional_last_user_at=self.now,
                          professional_event_digest=self.origin.confirmation_event_digest)
        self.assertFalse(permit_valid(self.job, alleged, self.now))
        self.assertEqual(self.coordinator(notification_authority=lambda *_: alleged).dispatch(self.job.job_key),
                         'NO_PROFESSIONAL_WINDOW')
        self.assertEqual(self.gets, [])

    def test_expired_professional_window_cannot_be_extended_by_authority_until(self):
        expired_origin = replace(self.origin, professional_event_at=self.now-timedelta(hours=25))
        job = replace(self.job, origin=expired_origin)
        self.assertIsNone(original_professional_permit(job, authority_until=self.now+timedelta(days=2), now=self.now))

    def test_accepted_result_is_not_delivered_and_restart_does_not_send_twice(self):
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'ACCEPTED_NOT_DELIVERED')
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'ACCEPTED_NOT_DELIVERED')
        self.assertEqual((len(self.posts), len(self.gets), self.queue.claims), (1, 1, 1))

    def test_timeout_is_unknown_and_never_retried(self):
        self.delivery_outcome = TimeoutError('synthetic provider timeout')
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'UNKNOWN')
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'UNKNOWN')
        self.assertEqual((len(self.posts), self.queue.claims), (1, 1))

    def test_lost_claim_commit_ack_prevents_post_and_retry(self):
        self.queue.lose_claim_ack = True
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'CLAIM_UNCERTAIN_NO_SEND')
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'ATTEMPTED')
        self.assertEqual((len(self.posts), len(self.sends), self.queue.claims), (0, 0, 1))

    def test_slow_media_check_expires_fresh_calendar_read_immediately_before_post(self):
        self.after_media = lambda: setattr(self, 'now', self.now+timedelta(seconds=6))
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'FAILED')
        self.assertEqual(self.posts, [])
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'FAILED')
        self.assertEqual(self.queue.claims, 1)

    def test_notification_revoked_after_media_check_cannot_post(self):
        self.after_media = lambda: setattr(self, 'authorized', False)
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'FAILED')
        self.assertEqual(self.posts, [])

    def test_pending_change_pauses_without_consuming_attempt_then_can_resume(self):
        self.queue.positions[self.origin.session_id] = replace(self.job.position, pending_change=True)
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'BOOKING_CHANGE_PENDING')
        self.assertEqual(self.queue.jobs[self.job.job_key].state, 'PENDING')
        self.assertEqual(self.queue.claims, 0)
        self.queue.positions[self.origin.session_id] = self.job.position
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'ACCEPTED_NOT_DELIVERED')

    def test_applied_cancel_or_reschedule_invalidates_old_job(self):
        for position in (replace(self.job.position, active=False), replace(self.job.position, booking_revision=1,
                state_sha256='e'*64, provider_intent_sha256='f'*64)):
            with self.subTest(position=position):
                self.queue = MemoryQueue(self.job)
                self.queue.positions[self.origin.session_id] = position
                self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'BOOKING_CHANGED')
                self.assertEqual(self.queue.jobs[self.job.job_key].state, 'CANCELLED')
        self.assertEqual(self.posts, [])

    def test_same_booking_lock_blocks_parallel_change_or_second_dispatcher(self):
        self.queue.lock_available = False
        self.assertEqual(self.coordinator().dispatch(self.job.job_key), 'OTHER_OPERATION_ACTIVE')
        self.assertEqual((self.gets, self.posts, self.queue.claims), ([], [], 0))

    def test_scanner_processes_older_booking_even_when_newer_session_exists(self):
        second_origin = replace(self.origin, session_id='v8s-another-synthetic-booking', origin_sha256='c'*64)
        second = job_fixture(second_origin, now=self.now)
        self.queue.jobs[second.job_key] = second
        self.queue.positions[second_origin.session_id] = second.position
        result = self.coordinator().run_once()
        self.assertEqual(result['results'], ['ACCEPTED_NOT_DELIVERED', 'ACCEPTED_NOT_DELIVERED'])
        self.assertEqual(len(self.posts), 2)

    def test_revision_projection_requires_immutable_provider_intent_fingerprint(self):
        self.assertFalse(valid_position(self.origin, replace(self.job.position, booking_revision=1)))
        self.assertFalse(valid_position(self.origin, replace(self.job.position, booking_revision=True)))
        self.assertFalse(valid_position(self.origin, replace(self.job.position, provider_intent_sha256='unverified')))

    def test_enqueue_scanner_advances_beyond_the_first_page_of_old_bookings(self):
        sessions, reads, enqueued = ['v8s-a', 'v8s-b', 'v8s-c', 'v8s-d', 'v8s-e'], [], []

        class Scanner(PgSessionBriefingStore):
            def eligible_sessions(self, *, limit=20, after_session_id=None):
                reads.append(after_session_id)
                return [sid for sid in sessions if after_session_id is None or sid > after_session_id][:limit]

            def enqueue_once(self, session_id, **kwargs):
                enqueued.append(session_id)
                return 'NOT_SCHEDULED'

        store = Scanner(lambda: self.fail('Synthetic scanner must not connect'),
            clinic_id=self.origin.clinic_id, professional_sender=self.origin.professional_sender,
            phone_id=self.origin.phone_id, digest_key=KEY, origin_loader=lambda _: self.origin,
            position_loader=lambda _: self.job.position, current_authority=lambda: True, enabled=True)
        self.assertEqual(store.enqueue_scheduled(limit=2), ['NOT_SCHEDULED'] * len(sessions))
        self.assertEqual(reads, [None, 'v8s-b', 'v8s-d'])
        self.assertEqual(enqueued, sessions)

    def test_unverified_delivery_or_foreign_recipient_never_opens_database(self):
        def forbidden(): self.fail('Foreign callback must not open database')
        store = PgSessionBriefingStore(forbidden, clinic_id=self.origin.clinic_id,
            professional_sender=self.origin.professional_sender, phone_id=self.origin.phone_id,
            digest_key=KEY, origin_loader=lambda _: self.origin, position_loader=lambda _: self.job.position,
            current_authority=lambda: True, enabled=True)
        event = BriefingDelivery(self.origin.clinic_id, '5511000000000', self.origin.phone_id,
                                'wamid.callback', 'a'*64, 'delivered', self.now)
        self.assertEqual(store.process_receipt(b'synthetic', 'signature', source_session_id=self.origin.session_id,
            verify_status=lambda *_: event), 'DENIED')
        self.assertEqual(store.process_receipt(b'synthetic', 'signature', source_session_id=self.origin.session_id,
            verify_status=lambda *_: {'claimed': 'DELIVERED'}), 'DENIED')


if __name__ == '__main__':
    unittest.main()
