"""Regression gates for the bounded, consent-based synthetic pilot."""
from dataclasses import replace
from datetime import timedelta
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pilot_flow_scenario import PilotLab, run
from nexus_adaptacao.advance_bridge import AdvanceRejected
from nexus_adaptacao.calendar_saga import SimulatedInterruption
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda, _decode, _encode
from nexus_adaptacao.workflow import Booking, ClientPreference


class PilotFlowPolicyTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.lab = PilotLab(temporary.name)

    def first_offer(self):
        self.lab.cancel_ana()
        return self.lab.next_offer('bruno', 'H1', 0)

    def first_move(self):
        offer = self.first_offer()
        result = self.lab.advance.submit(offer.offer_id, 'H1', 'move-bruno', now=self.lab.now)
        self.assertEqual(result.status, 'confirmed')
        return self.lab.next_offer('carla', 'H2', 1)

    def test_golden_flow_records_recovery_without_inventing_revenue(self):
        report = run()
        self.assertEqual(report['automatic_moves'], 2)
        self.assertEqual(report['offer_parent_depths'], [0, 1, 2])
        self.assertEqual(report['metrics']['recovered_vacancies_vs_cancel_only'], 1)
        self.assertIsNone(report['metrics']['realized_revenue'])
        self.assertEqual(report['messages_sent'], 0)
        self.assertFalse(report['google_written'])
        self.assertFalse(report['production_ready'])

    def test_decline_preserves_original_and_does_not_contact_same_candidate_again(self):
        offer = self.first_offer()
        result = self.lab.engine.respond(offer.offer_id, None, now=self.lab.now)
        self.assertEqual(result.decision['status'], 'declined')
        self.assertEqual(result.newly_prepared, ())  # Nobody else accepts H1 in this fixture.
        self.assertEqual(self.lab.positions(), {'bruno': 'H2', 'carla': 'H3'})
        self.assertEqual(self.lab.engine.tick(now=self.lab.now).newly_prepared, ())

    def test_silence_expires_and_late_acceptance_cannot_move_patient(self):
        offer = self.first_offer()
        self.lab.now += timedelta(seconds=301)
        self.lab.reopen()
        self.lab.engine.tick(now=self.lab.now)
        with self.assertRaises(AdvanceRejected):
            self.lab.advance.stage(offer.offer_id, 'H1', 'late', now=self.lab.now)
        self.assertEqual(self.lab.positions(), {'bruno': 'H2', 'carla': 'H3'})

    def test_withdrawn_contact_permission_blocks_pending_offer(self):
        offer = self.first_offer()
        with self.lab.agenda.lock:
            self.lab.agenda.patients['bruno'] = replace(
                self.lab.agenda.patients['bruno'], contact_authorized=False)
        self.lab.reopen()
        self.assertEqual(self.lab.engine.tick(now=self.lab.now).newly_prepared, ())
        with self.assertRaises(AdvanceRejected):
            self.lab.advance.stage(offer.offer_id, 'H1', 'withdrawn', now=self.lab.now)
        self.assertEqual(self.lab.positions()['bruno'], 'H2')

    def test_eligible_waitlist_fills_directly_without_moving_booked_patients(self):
        with self.lab.agenda.lock:
            self.lab.agenda.patients['diego'] = replace(
                self.lab.agenda.patients['diego'], not_before=self.lab.agenda.slots['H1'].start)
        self.lab.cancel_ana()
        offer = self.lab.next_offer('diego', 'H1', 0)
        self.assertEqual(self.lab.booking.submit(offer.offer_id, 'H1', 'wait-first',
                                                now=self.lab.now).status, 'confirmed')
        self.assertEqual(self.lab.positions(), {'bruno': 'H2', 'carla': 'H3', 'diego': 'H1'})
        self.assertFalse(any(x.event == 'antecipacao_confirmada' for x in self.lab.agenda.audit))

    def test_third_booked_patient_is_not_moved_when_no_waiter_is_eligible(self):
        with self.lab.agenda.lock:
            h3 = self.lab.agenda.slots['H3']
            self.lab.agenda.slots['H4'] = replace(h3, slot_id='H4',
                                                 start=h3.start + timedelta(days=1),
                                                 end=h3.end + timedelta(days=1))
            self.lab.agenda.patients['extra'] = ClientPreference('extra', 'consulta', True)
            self.lab.agenda.bookings['extra-booking'] = Booking('extra-booking', 'extra', 'consulta', 'H4')
            self.lab.agenda.patients['diego'] = replace(
                self.lab.agenda.patients['diego'], contact_authorized=False)
        offer = self.first_move()
        self.assertEqual(self.lab.advance.submit(offer.offer_id, 'H2', 'move-carla',
                                                now=self.lab.now).status, 'confirmed')
        self.lab.reopen()
        result = self.lab.engine.tick(now=self.lab.now)
        self.assertEqual(result.newly_prepared, ())
        self.assertEqual(self.lab.positions()['extra'], 'H4')
        self.assertEqual(next(x for x in result.queue if x['slot_id'] == 'H3')['depth'], 2)

    def test_crash_after_provider_commit_preserves_second_move_lineage(self):
        offer = self.first_move()
        self.lab.advance.stage(offer.offer_id, 'H2', 'move-carla', now=self.lab.now)
        with self.assertRaises(SimulatedInterruption):
            self.lab.advance.process('move-carla', interrupt_at='after_external')
        self.lab.reopen()
        self.assertEqual(self.lab.advance.process('move-carla').status, 'confirmed')
        self.lab.next_offer('diego', 'H3', 2)

    def test_pending_offer_at_budget_boundary_is_rejected_before_provider(self):
        offer = self.first_offer()
        with self.lab.agenda.lock:
            self.lab.agenda.lock.db.execute('UPDATE cascade_offer_lineage SET depth=2')
        with self.assertRaises(AdvanceRejected):
            self.lab.advance.stage(offer.offer_id, 'H1', 'too-deep', now=self.lab.now)
        self.assertEqual(self.lab.positions()['bruno'], 'H2')

    def test_policy_changed_after_staging_requires_review_without_new_write(self):
        offer = self.first_offer()
        self.lab.advance.stage(offer.offer_id, 'H1', 'policy-race', now=self.lab.now)
        with self.lab.agenda.lock:
            self.lab.agenda.lock.db.execute('UPDATE cascade_offer_lineage SET depth=2')
        self.lab.reopen()
        result = self.lab.advance.process('policy-race')
        self.assertEqual((result.status, result.reason),
                         ('review_required', 'AUTOMATIC_POLICY_REVIEW_REQUIRED'))
        self.assertIsNone(result.freed_slot_id)
        self.assertTrue(self.lab.agenda.internal_holds)
        self.assertEqual(self.lab.positions()['bruno'], 'H2')
        with self.lab.saga._connect() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM saga_intents WHERE request_id=?',
                                         ('policy-race',)).fetchone())

    def test_single_slot_invitation_does_not_branch(self):
        offer = self.first_offer()
        self.assertEqual(offer.option_ids, ('H1',))
        rejected = self.lab.engine.respond(offer.offer_id, 'H3', now=self.lab.now)
        self.assertEqual(rejected.decision['status'], 'rejected')
        self.assertEqual(self.lab.positions()['bruno'], 'H2')

    def test_policy_change_during_provider_write_cannot_claim_local_confirmation(self):
        offer = self.first_offer()
        self.lab.advance.stage(offer.offer_id, 'H1', 'policy-during-write', now=self.lab.now)
        original_submit = self.lab.saga.submit

        def change_policy_after_write(*args, **kwargs):
            result = original_submit(*args, **kwargs)
            with self.lab.agenda.lock:
                self.lab.agenda.lock.db.execute('UPDATE cascade_offer_lineage SET depth=2')
            return result

        with patch.object(self.lab.saga, 'submit', side_effect=change_policy_after_write):
            result = self.lab.advance.process('policy-during-write')
        self.assertEqual((result.status, result.reason),
                         ('review_required', 'AUTOMATIC_POLICY_REVIEW_REQUIRED'))
        self.assertIsNone(result.freed_slot_id)
        self.assertEqual(self.lab.positions()['bruno'], 'H2')
        self.assertTrue(self.lab.agenda.internal_holds)
        with self.lab.agenda.lock:
            self.assertIsNone(self.lab.agenda.lock.db.execute(
                "SELECT 1 FROM cascade_events WHERE event_key='protected-move:policy-during-write'"
            ).fetchone())

    def test_invalid_depth_settings_rejected(self):
        for value in (True, False, 0, -1, 2.0, 129, '2'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                CascadeEngine(self.lab.agenda, refresh=lambda now: None, max_depth=value)

    def test_existing_directory_cannot_be_reused_as_disposable_lab(self):
        with self.assertRaises(ValueError):
            PilotLab(self.lab.root)


class BookingMovementPolicyTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # Reuse the synthetic seed, then isolate one booked patient's alternatives.
        self.lab = PilotLab(temporary.name)
        with self.lab.agenda.lock:
            self.lab.agenda.bookings = {'visit': Booking('visit', 'carla', 'consulta', 'H3')}
            self.lab.agenda.patients['carla'] = replace(self.lab.agenda.patients['carla'],
                                                       not_before=self.lab.agenda.slots['H1'].start)
        self.offer = self.lab.agenda.create_offer('carla', now=self.lab.now)
        self.assertEqual(self.lab.agenda.respond(self.offer.offer_id, 'H2', now=self.lab.now).status,
                         'confirmed')

    def test_one_automatic_move_per_booking_survives_restart_and_replay(self):
        agenda = DurableAgenda.open(self.lab.path, self.lab.clinic)
        self.assertIsNone(agenda.create_offer('carla', now=self.lab.now))
        self.assertEqual(agenda.respond(self.offer.offer_id, 'H2', now=self.lab.now).status,
                         'already_confirmed')
        self.assertEqual(sum(x.event == 'antecipacao_confirmada' for x in agenda.audit), 1)

    def test_patient_request_can_postpone_locally_without_resetting_automatic_limit(self):
        agenda = DurableAgenda.open(self.lab.path, self.lab.clinic)
        offer = agenda.create_patient_requested_offer('carla', now=self.lab.now)
        self.assertIn('H3', offer.option_ids)
        decision = agenda.respond(offer.offer_id, 'H3', now=self.lab.now)
        self.assertEqual(decision.reason, 'remarcacao_solicitada_paciente_confirmada')
        self.assertIsNone(DurableAgenda.open(self.lab.path, self.lab.clinic).create_offer(
            'carla', now=self.lab.now))

    def test_new_booking_for_same_patient_does_not_inherit_previous_booking_limit(self):
        agenda = self.lab.agenda
        agenda.confirm_cancel('visit', now=self.lab.now)
        with agenda.lock:
            agenda.patients['carla'] = replace(agenda.patients['carla'], waiting_for_new_appointment=True)
        offer = agenda.create_offer('carla', now=self.lab.now)
        decision = agenda.respond(offer.offer_id, 'H3', now=self.lab.now)
        self.assertNotEqual(decision.booking_id, 'visit')
        self.assertIsNotNone(agenda.create_offer('carla', now=self.lab.now))

    def test_legacy_offer_defaults_to_nexus_and_legacy_audit_still_enforces_limit(self):
        raw = _encode(self.offer)
        raw['fields'].pop('initiator')
        self.assertEqual(_decode(raw).initiator, 'nexus')
        self.assertIsNone(DurableAgenda.open(self.lab.path, self.lab.clinic).create_offer(
            'carla', now=self.lab.now))

    def test_patient_menu_cannot_be_reused_as_automatic_cascade_offer(self):
        # An explicit request and an automatic invitation must retain different provenance.
        with self.lab.agenda.lock:
            self.lab.agenda.bookings['visit'] = replace(self.lab.agenda.bookings['visit'], booking_id='visit2')
            self.lab.agenda.bookings['visit2'] = self.lab.agenda.bookings.pop('visit')
        offer = self.lab.agenda.create_patient_requested_offer('carla', now=self.lab.now)
        self.assertEqual(offer.initiator, 'patient')
        self.assertIsNone(self.lab.agenda.next_offer_for_vacancy('H1', now=self.lab.now,
                                                              single_slot=True))


if __name__ == '__main__':
    unittest.main()
