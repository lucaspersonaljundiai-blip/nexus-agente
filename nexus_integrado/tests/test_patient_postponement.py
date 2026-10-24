"""Protected patient-requested postponements; synthetic SQLite providers only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from nexus_adaptacao.advance_bridge import AdvanceBridge, AdvanceRejected
from nexus_adaptacao.booking_bridge import BookingBridge, BridgeInterruption
from nexus_adaptacao.calendar_saga import CalendarSaga, SimulatedInterruption
from nexus_adaptacao.cancel_bridge import CancelBridge
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.dashboard import build_report, from_simulated_agenda
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.integrity import inspect_agenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from test_advance_bridge import fixture, NOW


class PatientPostponementTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / 'agenda.sqlite'
        DurableAgenda.create(self.path, 'patient-request', fixture())
        self.reopen()
        offer = self.agenda.create_offer('p0', now=NOW)
        initial = self.booking.submit(offer.offer_id, 's1', 'initial', now=NOW)
        self.assertEqual(initial.status, 'confirmed')
        self.booking_id = initial.booking_id
        with self.agenda.lock:
            raw = self.agenda.lock.db.execute(
                'SELECT command_json FROM booking_bridge WHERE request_id=?', ('initial',)
            ).fetchone()[0]
        self.origin = self.saga._deserialize(raw)

    def reopen(self):
        self.agenda = DurableAgenda.open(self.path, 'patient-request')
        self.provider = SQLiteMockCalendar(self.root / 'provider.sqlite')
        self.saga = CalendarSaga(self.root / 'saga.sqlite', self.provider)
        self.booking = BookingBridge(self.path, 'patient-request', self.saga)
        self.bridge = AdvanceBridge(self.path, 'patient-request', self.saga)

    def requested_offer(self, *, now=NOW):
        offer = self.agenda.create_patient_requested_offer('p0', now=now)
        self.assertEqual(offer.initiator, 'patient')
        return offer

    def stage(self, *, target='s3', request='postpone'):
        offer = self.requested_offer()
        result = self.bridge.stage(offer.offer_id, target, request, now=NOW)
        return offer, result

    def current_slot(self):
        return DurableAgenda.open(self.path, 'patient-request').bookings[self.booking_id].slot_id

    def assert_single_move(self, target='s3'):
        self.reopen()
        self.assertEqual(self.current_slot(), target)
        events = self.provider.events(self.origin.calendar_id)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][0], self.origin.event_id)
        self.assertEqual(events[0][3], self.agenda.slots[target].start.isoformat())
        self.assertEqual(self.provider.revision(self.origin.calendar_id), 2)
        self.assertEqual(inspect_agenda(self.agenda)['issues'], {})

    def test_patient_can_postpone_same_event_and_free_old_slot_after_commit(self):
        offer = self.requested_offer()
        result = self.bridge.submit(offer.offer_id, 's3', 'postpone', now=NOW)
        self.assertEqual((result.status, result.booking_id, result.freed_slot_id),
                         ('confirmed', self.booking_id, 's1'))
        self.assert_single_move()
        with self.agenda.lock:
            queue = self.agenda.lock.db.execute(
                'SELECT slot_id,depth FROM cascade_jobs').fetchall()
        self.assertEqual(queue, [('s1', 0)])
        self.assertEqual(self.agenda.active_count(), 1)
        self.assertFalse(result.google_written)
        self.assertEqual(result.messages_sent, 0)

    def test_staging_preserves_original_and_holds_target_without_new_vacancy(self):
        _, result = self.stage()
        self.assertEqual(result.status, 'pending_external')
        self.assertIsNone(result.freed_slot_id)
        self.assertEqual(self.current_slot(), 's1')
        self.reopen()
        available = {s.slot_id for s in self.agenda.available_for('p1', now=NOW)}
        self.assertNotIn('s1', available)
        self.assertNotIn('s3', available)
        self.assertEqual(self.provider.revision(self.origin.calendar_id), 1)
        self.assertEqual(self.bridge.cascade.tick(now=NOW).newly_prepared, ())

    def test_automatic_offer_cannot_postpone_even_if_menu_is_corrupted(self):
        offer = self.requested_offer()
        # Simulate a mismatched stored menu; automatic provenance never permits delay.
        with self.agenda.lock:
            self.agenda.offers[offer.offer_id].initiator = 'nexus'
        with self.assertRaises(AdvanceRejected):
            self.bridge.stage(offer.offer_id, 's3', 'automatic-delay', now=NOW)
        self.assertEqual(self.current_slot(), 's1')
        self.assertEqual(self.provider.revision(self.origin.calendar_id), 1)

    def test_postponement_replay_and_concurrent_processing_do_not_duplicate(self):
        self.stage()
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: self.bridge.process('postpone'), range(3)))
        self.assertTrue(all(r.status == 'confirmed' for r in results))
        self.assert_single_move()
        self.assertEqual(self.bridge.process('postpone'), results[0])
        with self.agenda.lock:
            self.assertEqual(self.agenda.lock.db.execute(
                'SELECT COUNT(*) FROM cascade_events').fetchone()[0], 1)

    def test_restart_after_external_write_retains_old_local_hold_until_recovery(self):
        self.stage()
        with self.assertRaises(SimulatedInterruption):
            self.bridge.process('postpone', interrupt_at='after_external')
        self.assertEqual(self.current_slot(), 's1')
        self.reopen()
        self.assertTrue(self.agenda.internal_holds)
        self.assertEqual(self.bridge.recover()[0].status, 'confirmed')
        self.assert_single_move()

    def test_restart_after_saga_commit_recovers_same_request(self):
        self.stage()
        with self.assertRaises(BridgeInterruption):
            self.bridge.process('postpone', interrupt_at='after_saga')
        self.assertEqual(self.current_slot(), 's1')
        self.reopen()
        self.assertEqual(self.bridge.process('postpone').status, 'confirmed')
        self.assert_single_move()

    def test_local_queue_failure_rolls_back_booking_hold_and_audit_then_recovers(self):
        self.stage()
        with patch.object(CascadeEngine, '_enqueue', side_effect=sqlite3.OperationalError('test')):
            with self.assertRaises(sqlite3.OperationalError):
                self.bridge.process('postpone')
        self.reopen()
        self.assertEqual(self.current_slot(), 's1')
        self.assertTrue(self.agenda.internal_holds)
        self.assertFalse(any(x.event == 'remarcacao_solicitada_paciente_confirmada'
                             for x in self.agenda.audit))
        self.assertEqual(self.bridge.process('postpone').status, 'confirmed')
        self.assert_single_move()

    def test_provider_conflict_requires_review_and_never_frees_old_slot(self):
        self.stage()
        target = self.agenda.slots['s3']
        self.provider.change(operation='create', calendar_id=self.origin.calendar_id,
                             event_id='other-event', professional_id=target.professional_id,
                             unit_id=target.unit_id, start=target.start, end=target.end,
                             idempotency_key='other-person', expected_revision=1)
        result = self.bridge.process('postpone')
        self.assertEqual(result.status, 'review_required')
        self.assertIsNone(result.freed_slot_id)
        self.assertEqual(self.current_slot(), 's1')
        self.reopen()
        self.assertTrue(self.agenda.internal_holds)
        with self.agenda.lock:
            self.assertEqual(self.agenda.lock.db.execute(
                'SELECT COUNT(*) FROM cascade_events').fetchone()[0], 0)

    def test_patient_postponement_does_not_reset_used_automatic_allowance(self):
        automatic = self.agenda.create_offer('p0', now=NOW)
        self.assertEqual(self.bridge.submit(automatic.offer_id, 's0', 'automatic', now=NOW).status,
                         'confirmed')
        self.reopen()
        self.assertIsNone(self.agenda.create_offer('p0', now=NOW))
        requested = self.requested_offer()
        self.assertEqual(self.bridge.submit(requested.offer_id, 's3', 'postpone', now=NOW).status,
                         'confirmed')
        self.reopen()
        self.assertIsNone(self.agenda.create_offer('p0', now=NOW))
        self.assertEqual(sum(x.event == 'antecipacao_confirmada' for x in self.agenda.audit), 1)
        self.assertEqual(sum(x.event == 'remarcacao_solicitada_paciente_confirmada'
                             for x in self.agenda.audit), 1)

    def test_two_separate_patient_requests_keep_binding_without_consuming_auto_allowance(self):
        for target in ('s2', 's3'):
            self.reopen()
            offer = self.requested_offer()
            result = self.bridge.submit(offer.offer_id, target, 'request-' + target, now=NOW)
            self.assertEqual(result.status, 'confirmed')
        self.reopen()
        self.assertEqual(self.current_slot(), 's3')
        self.assertEqual(len(self.provider.events(self.origin.calendar_id)), 1)
        self.assertEqual(self.provider.revision(self.origin.calendar_id), 3)
        self.assertIsNotNone(self.agenda.create_offer('p0', now=NOW))
        self.assertFalse(any(x.event == 'antecipacao_confirmada' for x in self.agenda.audit))

    def test_cancel_after_postponement_uses_current_event_binding(self):
        offer = self.requested_offer()
        self.bridge.submit(offer.offer_id, 's3', 'postpone', now=NOW)
        self.reopen()
        cancel = CancelBridge(self.path, 'patient-request', self.saga)
        result = cancel.submit(self.booking_id, 'cancel-after', now=NOW)
        self.assertEqual((result.status, result.freed_slot_id), ('confirmed', 's3'))
        self.assertEqual(self.provider.events(self.origin.calendar_id), ())
        self.reopen()
        self.assertEqual(self.agenda.active_count(), 0)

    def test_filling_vacancy_after_patient_request_counts_only_new_booking(self):
        accepted_at = NOW + timedelta(minutes=1)
        offer = self.requested_offer(now=accepted_at)
        self.bridge.submit(offer.offer_id, 's3', 'postpone', now=accepted_at)
        self.reopen()
        engine = CascadeEngine(self.agenda, refresh=lambda now: None, waiting_list_first=True)
        tick = engine.tick(now=accepted_at)
        waiting, = tick.newly_prepared
        self.assertEqual((waiting.patient_token, waiting.option_ids, waiting.depth), ('p1', ('s1',), 0))
        result = self.booking.submit(waiting.offer_id, 's1', 'waiting-booking',
                                     now=accepted_at + timedelta(minutes=1))
        self.assertEqual(result.status, 'confirmed')
        self.reopen()
        self.assertTrue(any(x.event == 'vaga_liberada_por_remarcacao_solicitada'
                            for x in self.agenda.audit))
        events, slots = from_simulated_agenda(self.agenda, clinic_id='patient-request',
                                             specialty='physiotherapy', value_brl='100')
        report = build_report(events, slots, start=accepted_at)
        self.assertEqual((report['new_bookings'], report['recovered'], report['advances']), (1, 1, 0))
        self.assertEqual(report['potential_brl'], '100.00')
        self.assertTrue(report['demo_only'])


if __name__ == '__main__':
    unittest.main()
