"""Independent acceptance probes for #47/#48, using in-memory simulation only.

Run: python -m unittest discover -s tests -p test_morpheus_operational_scenario_a.py -v
Known acceptance failures are intentionally NOT skipped or marked expectedFailure.
No Meta signature, PostgreSQL, OAuth or provider delivery is exercised here.
"""
import socket
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from nexus_adaptacao.family_pilot_lab import (
    FamilyClinicPilot, FAMILY_TESTERS, DOCTOR, FICTITIOUS_SLOTS,
)


class MorpheusOperationalScenarioA(unittest.TestCase):
    def setUp(self):
        self.clinic = FamilyClinicPilot()
        self.sequence = 0
        # Any accidental external transport fails the acceptance run.
        self.network = patch.object(socket.socket, "connect",
                                    side_effect=AssertionError("Network forbidden"))
        self.network.start()
        self.addCleanup(self.network.stop)

    def send(self, tester, message, identity=None):
        self.sequence += 1
        return self.clinic.receive(tester=tester,
            message_id=identity or f"mock.message.scenario-{self.sequence}",
            message=message)

    def intake(self, tester, exams=False):
        self.assertEqual(self.clinic.begin(tester).status, "awaiting_motive")
        self.assertEqual(self.send(tester, "avaliacao odontologica ficticia").status,
                         "awaiting_kind")
        self.assertEqual(self.send(tester, "1").status, "awaiting_exams")
        turn = self.send(tester, "1" if exams else "2")
        self.assertEqual(turn.status, "awaiting_exam_names" if exams else "choose_slot")
        return turn

    def test_a_booking_confirmation_replay_and_doctor_summary(self):
        patient = FAMILY_TESTERS[0]
        self.intake(patient, exams=True)
        menu = self.send(patient, "radiografia ficticia; tomografia ficticia")
        self.assertEqual(menu.status, "choose_slot")
        for slot in FICTITIOUS_SLOTS:
            self.assertIn(slot.label, menu.text)
        self.assertEqual(self.clinic.summary()["fictional_slots_booked"], 0)
        selection = self.send(patient, "1")
        self.assertEqual(selection.status, "awaiting_confirmation")
        self.assertEqual(selection.slot_id, FICTITIOUS_SLOTS[0].slot_id)
        self.assertEqual(self.clinic.doctor_view(actor=DOCTOR)["confirmed"], 0)
        confirmed = self.send(patient, "CONFIRMAR", "mock.message.confirm-once")
        self.assertEqual(confirmed.status, "confirmed_simulated")
        replay = self.send(patient, "CONFIRMAR", "mock.message.confirm-once")
        self.assertEqual(replay, confirmed)
        self.assertEqual(self.send(patient, "CONFIRMAR").status, "already_booked")
        self.assertEqual(self.clinic.summary()["fictional_slots_booked"], 1)
        doctor = self.clinic.doctor_command(actor=DOCTOR, message="RESUMO")
        reserved = [row for row in doctor["agenda"] if row["status"] == "reservado"]
        self.assertEqual(len(reserved), 1)
        self.assertEqual(reserved[0]["horario"], FICTITIOUS_SLOTS[0].label)
        self.assertEqual(reserved[0]["briefing"], confirmed.briefing)
        self.assertEqual(set(reserved[0]["briefing"]),
                         {"motivo_consulta", "tipo_consulta", "possui_exames", "quais_exames"})
        self.assertEqual(doctor["outbound_messages"], 0)
        self.assertEqual(doctor["external_calendar_writes"], 0)

    def test_a_selection_and_nonconfirmation_never_reserve(self):
        patient = FAMILY_TESTERS[0]
        self.intake(patient)
        self.send(patient, "1")
        for message in ("sim", "ok", "2", " "):
            self.assertEqual(self.send(patient, message).status, "awaiting_confirmation")
            self.assertEqual(self.clinic.summary()["fictional_slots_booked"], 0)
        self.assertEqual(self.send(patient, "VOLTAR").status, "choose_slot")
        self.assertEqual(self.send(patient, "CONFIRMAR").status, "invalid_choice")
        self.assertEqual(self.clinic.summary()["fictional_slots_booked"], 0)

    def test_d_concurrent_confirmations_keep_one_winner(self):
        patients = FAMILY_TESTERS[:2]
        for patient in patients:
            self.intake(patient)
            self.send(patient, "1")
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.clinic.receive, tester=patient,
                       message_id=f"mock.message.race-{index}", message="CONFIRMAR")
                       for index, patient in enumerate(patients)]
            statuses = [future.result().status for future in futures]
        self.assertCountEqual(statuses, ["confirmed_simulated", "slot_taken"])
        self.assertEqual(self.clinic.summary()["fictional_slots_booked"], 1)

    def test_d_menu_number_must_not_silently_change_slot_after_other_booking(self):
        a, b = FAMILY_TESTERS[:2]
        self.intake(a)
        offered_to_b = self.intake(b)
        self.assertIn("1. " + FICTITIOUS_SLOTS[0].label, offered_to_b.text)
        self.send(a, "1")
        self.send(a, "CONFIRMAR")
        selection = self.send(b, "1")
        # A refreshed menu or rejection is safe; silently selecting another
        # time under the old number is not the user's original selection.
        if selection.status == "awaiting_confirmation":
            self.assertEqual(selection.slot_id, FICTITIOUS_SLOTS[0].slot_id,
                             "Previously offered number silently selected another slot")
        else:
            self.assertIn(selection.status, ("slot_taken", "choose_slot", "invalid_choice"))

    def test_d_event_identity_collision_does_not_modify_booking(self):
        patient = FAMILY_TESTERS[0]
        self.intake(patient)
        self.send(patient, "1", "mock.message.pick")
        with self.assertRaises(ValueError):
            self.send(patient, "2", "mock.message.pick")
        self.assertEqual(self.clinic.summary()["fictional_slots_booked"], 0)
        self.assertEqual(self.send(patient, "CONFIRMAR").slot_id,
                         FICTITIOUS_SLOTS[0].slot_id)

    def test_d_patient_cannot_read_doctor_summary(self):
        self.intake(FAMILY_TESTERS[0])
        with self.assertRaises(PermissionError):
            self.clinic.doctor_command(actor=FAMILY_TESTERS[0], message="RESUMO")

    def test_a_exam_presence_answer_is_not_an_exam_description(self):
        for answer in ("sim", "tenho", "nao sei", "1"):
            with self.subTest(answer=answer):
                self.clinic = FamilyClinicPilot()
                patient = FAMILY_TESTERS[0]
                self.intake(patient, exams=True)
                turn = self.send(patient, answer)
                self.assertIn(turn.status, ("awaiting_exam_names", "invalid_input", "invalid_choice"),
                              "Presence-only answer incorrectly unlocks appointment menu")
                self.assertIsNone(turn.briefing)
                self.assertEqual(self.clinic.summary()["fictional_slots_booked"], 0)

    def test_a_no_provider_effects_are_claimed(self):
        self.intake(FAMILY_TESTERS[0])
        summary = self.clinic.summary()
        for name in ("whatsapp_messages_sent", "calendar_events_created", "paid_ai_requests"):
            self.assertEqual(summary[name], 0)
        self.assertFalse(summary["external_integration_enabled"])


if __name__ == "__main__":
    unittest.main()
