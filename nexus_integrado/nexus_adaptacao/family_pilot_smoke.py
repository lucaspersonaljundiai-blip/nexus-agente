"""Private smoke check for four fictional bookings and doctor visibility.

Pure in-memory check. No Meta, Postgres, personal data, appointment APIs
or paid AI. Called only at boot when explicitly enabled by the operator.
"""
from __future__ import annotations

from .family_pilot_lab import FAMILY_TESTERS, DOCTOR, FamilyClinicPilot


def run_family_smoke() -> dict:
    clinic = FamilyClinicPilot()
    for index, tester in enumerate(FAMILY_TESTERS, 1):
        label = "p" + str(index)
        clinic.begin(tester)
        for step, message in enumerate(("avaliacao ficticia", "1", "2"), 1):
            turn = clinic.receive(tester=tester,
                message_id=f"mock.message.{label}-{step}",message=message)
        if turn.status != "choose_slot":
            raise AssertionError("Briefing did not reach fictional menu")
        choice = clinic.receive(tester=tester,
            message_id=f"mock.message.{label}-4",message="1")
        if choice.status != "awaiting_confirmation":
            raise AssertionError("No separate confirmation stage")
        confirmed = clinic.receive(tester=tester,
            message_id=f"mock.message.{label}-5",message="CONFIRMAR")
        if confirmed.status != "confirmed_simulated":
            raise AssertionError("Fictional booking failed")
    summary = clinic.summary()
    doctor = clinic.doctor_command(actor=DOCTOR,message="AGENDA")
    if (summary["confirmed_testers"] != 4 or
            summary["fictional_slots_booked"] != 4 or
            not summary["no_double_bookings"] or
            doctor["confirmed"] != 4 or doctor["available"] != 1):
        raise AssertionError("Family agenda consistency failed")
    if (summary["whatsapp_messages_sent"] != 0 or
            summary["calendar_events_created"] != 0 or
            doctor["outbound_messages"] != 0):
        raise AssertionError("Simulation must not make external changes")
    return {
        "ok": True, "patients_simulated": 4, "doctor_readonly": True,
        "distinct_bookings": 4, "no_double_bookings": True,
        "real_whatsapp_sends": 0, "real_appointments": 0,
    }
