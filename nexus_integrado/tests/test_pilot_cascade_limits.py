"""Pilot waitlist policy against the real durable local engine, no providers."""
from dataclasses import replace
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from test_cascade import NOW, original
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda


class PilotWaitlistPriorityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'pilot.sqlite'
        DurableAgenda.create(self.path, 'pilot', original())

    def engine(self, clinic='pilot', **kwargs):
        return CascadeEngine(DurableAgenda.open(self.path, clinic),
                             refresh=lambda now: None, **kwargs)

    def test_waitlist_precedes_already_booked_patients(self):
        result = self.engine(waiting_list_first=True).cancel('ba', now=NOW)
        offer, = result.newly_prepared
        self.assertEqual(offer.patient_token, 'd')
        accepted = self.engine().respond(offer.offer_id, 'd1', now=NOW)
        self.assertEqual(accepted.decision['status'], 'confirmed')
        self.assertIsNone(accepted.decision['freed_slot_id'])
        self.assertEqual(accepted.newly_prepared, ())
        state = DurableAgenda.open(self.path, 'pilot')
        self.assertEqual(state.bookings['bb'].slot_id, 'd2')
        self.assertEqual(state.bookings['bc'].slot_id, 'd3')
        self.assertFalse(result.google_written)
        self.assertEqual(result.messages_sent, 0)

    def test_policy_survives_restart_without_flag(self):
        self.engine(waiting_list_first=True)
        result = self.engine().cancel('ba', now=NOW)
        self.assertEqual(result.newly_prepared[0].patient_token, 'd')

    def test_existing_worker_reads_policy_on_next_transaction(self):
        old_worker = self.engine()
        self.engine(waiting_list_first=True)
        result = old_worker.cancel('ba', now=NOW)
        self.assertEqual(result.newly_prepared[0].patient_token, 'd')

    def test_policy_is_clinic_scoped_and_legacy_default_unchanged(self):
        DurableAgenda.create(self.path, 'other', original())
        self.engine(waiting_list_first=True)
        result = self.engine('other').cancel('ba', now=NOW)
        self.assertEqual(result.newly_prepared[0].patient_token, 'b')

    def test_incompatible_or_nonconsenting_waitlist_does_not_block(self):
        for preference in (replace(original().patients['d'], contact_authorized=False),
                           replace(original().patients['d'], allowed_unit_ids=frozenset({'elsewhere'}))):
            with self.subTest(preference=preference):
                clinic = 'case-' + str(preference.contact_authorized)
                state = original()
                state.patients['d'] = preference
                DurableAgenda.create(self.path, clinic, state)
                result = self.engine(clinic, waiting_list_first=True).cancel('ba', now=NOW)
                self.assertEqual(result.newly_prepared[0].patient_token, 'b')

    def test_decline_and_expiry_keep_other_bookings_and_continue_queue(self):
        for expire in (False, True):
            clinic = 'case-' + str(expire)
            DurableAgenda.create(self.path, clinic, original())
            engine = self.engine(clinic, waiting_list_first=True)
            offered = engine.cancel('ba', now=NOW).newly_prepared[0]
            self.assertEqual(offered.patient_token, 'd')
            result = (engine.tick(now=NOW + timedelta(minutes=21)) if expire else
                      engine.respond(offered.offer_id, None, now=NOW))
            self.assertEqual(result.newly_prepared[0].patient_token, 'b')
            self.assertEqual(DurableAgenda.open(self.path, clinic).bookings['bb'].slot_id, 'd2')

    def test_existing_offer_is_not_replaced_when_priority_changes(self):
        existing = self.engine().cancel('ba', now=NOW).newly_prepared[0]
        engine = self.engine(waiting_list_first=True)
        result = engine.tick(now=NOW)
        self.assertEqual(result.newly_prepared, ())
        self.assertEqual(result.queue[0]['offer_id'], existing.offer_id)
        self.assertEqual(engine.agenda.offers[existing.offer_id].status, 'pending')

    def test_invalid_policy_flag_is_rejected(self):
        for invalid in (1, 'yes', None):
            with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                self.engine(waiting_list_first=invalid)


if __name__ == '__main__':
    unittest.main()
