import unittest
from datetime import datetime, timedelta, timezone
from nexus_postpilot.doctor_disruption import Appointment, Kind, plan

TZ = timezone(timedelta(hours=-3))
NOW = datetime(2026, 10, 31, 9, tzinfo=TZ)

def appt(code, hour, doctor="doc"):
    start = NOW.replace(hour=hour)
    return Appointment(code, doctor, start, start + timedelta(minutes=30))

class TestDoctorDisruption(unittest.TestCase):
    def test_delay_next_two_only(self):
        p = plan("one", "doc", Kind.DELAY, NOW, [appt("c", 12), appt("b", 11), appt("a", 10)], 20)
        self.assertEqual([a.appointment_id for a in p.actions], ["a", "b"])
        self.assertTrue(p.approval_required)
        self.assertTrue(all(a.action == "notify_possible_delay" for a in p.actions))
    def test_emergency_no_other_doctors(self):
        p = plan("two", "doc", Kind.EMERGENCY, NOW, [appt("a", 10), appt("x", 11, "other"), appt("b", 12)])
        self.assertEqual([a.appointment_id for a in p.actions], ["a", "b"])
        self.assertTrue(all(a.action == "offer_reschedule" for a in p.actions))
    def test_repeat_deterministic(self):
        args = ("id", "doc", Kind.EMERGENCY, NOW, [appt("a", 10)])
        self.assertEqual(plan(*args), plan(*args))
    def test_invalid_fails_closed(self):
        with self.assertRaises(ValueError):
            plan("", "doc", Kind.EMERGENCY, NOW, [])
        with self.assertRaises(ValueError):
            plan("id", "doc", Kind.DELAY, NOW, [], 0)
        with self.assertRaises(ValueError):
            plan("id", "doc", Kind.EMERGENCY, NOW, [appt("x", 10), appt("x", 11)])
if __name__ == "__main__":
    unittest.main()
