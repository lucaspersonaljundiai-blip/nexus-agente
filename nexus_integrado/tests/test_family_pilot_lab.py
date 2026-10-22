"""End-to-end fictional family clinic rehearsal, no WhatsApp or Google calls."""
import unittest

from nexus_adaptacao.family_pilot_lab import FamilyClinicPilot, DOCTOR, FAMILY_TESTERS


def prepare(clinic, tester, label):
    clinic.begin(tester)
    for i, message in enumerate(("avaliacao ficticia", "1", "2"),1):
        result=clinic.receive(tester=tester,
            message_id=f"mock.message.{label}-{i}",message=message)
    return result


class FourPatientsOneDoctorTests(unittest.TestCase):
    def test_four_participants_fill_shared_schedule(self):
        clinic=FamilyClinicPilot()
        for i,tester in enumerate(FAMILY_TESTERS,1):
            label="t"+str(i)
            prepare(clinic,tester,label)
            selection=clinic.receive(tester=tester,
                message_id=f"mock.message.{label}-4",message="1")
            self.assertEqual(selection.status,"awaiting_confirmation")
            booked=clinic.receive(tester=tester,
                message_id=f"mock.message.{label}-5",message="CONFIRMAR")
            self.assertEqual(booked.status,"confirmed_simulated")
        summary=clinic.summary()
        self.assertEqual(summary["confirmed_testers"],4)
        self.assertEqual(summary["fictional_slots_booked"],4)
        self.assertTrue(summary["no_double_bookings"])
        self.assertEqual(summary["whatsapp_messages_sent"],0)
        self.assertEqual(summary["calendar_events_created"],0)
        doctor=clinic.doctor_command(actor=DOCTOR,message="AGENDA")
        self.assertEqual(doctor["confirmed"],4)
        self.assertEqual(doctor["available"],1)
        self.assertEqual(sum(bool(slot["briefing"]) for slot in doctor["agenda"]),4)
        self.assertTrue(all(slot["horario"] for slot in doctor["agenda"]))
        self.assertEqual(doctor["outbound_messages"],0)

    def test_booking_collision_is_rejected_and_second_can_choose_alternate(self):
        clinic=FamilyClinicPilot()
        for i,tester in enumerate(FAMILY_TESTERS[:2],1):
            label="test"+str(i)
            prepare(clinic,tester,label)
            clinic.receive(tester=tester,
                message_id=f"mock.message.{label}-4",message="1")
        a=clinic.receive(tester=FAMILY_TESTERS[0],
                         message_id="mock.message.test1-5",message="CONFIRMAR")
        b=clinic.receive(tester=FAMILY_TESTERS[1],
                         message_id="mock.message.test2-5",message="CONFIRMAR")
        self.assertEqual(a.status,"confirmed_simulated")
        self.assertEqual(b.status,"slot_taken")
        clinic.receive(tester=FAMILY_TESTERS[1],
                       message_id="mock.message.test2-6",message="1")
        c=clinic.receive(tester=FAMILY_TESTERS[1],
                         message_id="mock.message.test2-7",message="CONFIRMAR")
        self.assertEqual(c.status,"confirmed_simulated")
        self.assertEqual(clinic.summary()["fictional_slots_booked"],2)

    def test_doctor_is_read_only_and_not_patient(self):
        clinic=FamilyClinicPilot()
        with self.assertRaises(PermissionError):
            clinic.begin(DOCTOR)
        with self.assertRaises(PermissionError):
            clinic.doctor_command(actor=FAMILY_TESTERS[0],message="AGENDA")
        with self.assertRaises(ValueError):
            clinic.doctor_command(actor=DOCTOR,message="MARCAR")
        report=clinic.doctor_command(actor=DOCTOR,message="RESUMO")
        self.assertEqual(report["confirmed"],0)
        self.assertTrue(report["read_only"])

    def test_unregistered_person_denied(self):
        clinic=FamilyClinicPilot()
        with self.assertRaises(PermissionError):
            clinic.begin("mock.tester.desconhecido")


if __name__ == "__main__":
    unittest.main()
