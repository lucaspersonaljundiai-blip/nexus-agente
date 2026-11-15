import unittest
from scripts.v6_real_booking_orchestrator import BookingRequest, BookingState, schedule_real_booking


class Admission:
    def authorize(self, req):
        return True


class Ledger:
    def __init__(self, claim="CLAIMED", attempted=True, confirmed=True):
        self.claim_result = claim
        self.attempted = attempted
        self.confirmed = confirmed
    def claim(self, req):
        return self.claim_result
    def mark_write_attempted(self, req):
        return self.attempted
    def confirm(self, req, event):
        return self.confirmed


class Calendar:
    def __init__(self, existing=None, fail=False):
        self.existing, self.fail, self.calls = existing, fail, 0
    def lookup(self, req):
        return ('FOUND', self.existing) if self.existing is not None else ('ABSENT_VERIFIED', None)
    def verify_binding(self, req, event_id):
        return True
    def create(self, req):
        self.calls += 1
        if self.fail:
            raise TimeoutError()
        return "event-1"


class RealBookingTests(unittest.TestCase):
    def setUp(self):
        self.req = BookingRequest("nia-pilot-20261115-v6", "clinic", "patient", "doctor", "slot", "op")
    def test_first_write_confirms(self):
        cal = Calendar()
        self.assertEqual(schedule_real_booking(self.req, admission=Admission(), ledger=Ledger(), calendar=cal), BookingState.CONFIRMED)
        self.assertEqual(cal.calls, 1)
    def test_recovered_existing_event_never_rewrites(self):
        cal = Calendar(existing="existing-event")
        self.assertEqual(schedule_real_booking(self.req, admission=Admission(), ledger=Ledger(), calendar=cal), BookingState.CONFIRMED)
        self.assertEqual(cal.calls, 0)
    def test_unknown_claim_never_writes(self):
        cal = Calendar()
        self.assertEqual(schedule_real_booking(self.req, admission=Admission(), ledger=Ledger(claim="PENDING"), calendar=cal), BookingState.PENDING_RECONCILIATION)
        self.assertEqual(cal.calls, 0)
    def test_failed_attempt_stays_pending(self):
        cal = Calendar(fail=True)
        self.assertEqual(schedule_real_booking(self.req, admission=Admission(), ledger=Ledger(), calendar=cal), BookingState.PENDING_RECONCILIATION)
        self.assertEqual(cal.calls, 1)
    def test_missing_attempt_receipt_never_writes(self):
        cal = Calendar()
        self.assertEqual(schedule_real_booking(self.req, admission=Admission(), ledger=Ledger(attempted=False), calendar=cal), BookingState.PENDING_RECONCILIATION)
        self.assertEqual(cal.calls, 0)

    def test_unknown_readback_never_writes(self):
        cal = Calendar()
        cal.lookup = lambda req: ('UNKNOWN', None)
        self.assertEqual(schedule_real_booking(self.req, admission=Admission(), ledger=Ledger(), calendar=cal), BookingState.PENDING_RECONCILIATION)
        self.assertEqual(cal.calls, 0)

    def test_ledger_failure_never_writes(self):
        cal = Calendar()
        ledger = Ledger()
        ledger.claim = lambda req: (_ for _ in ()).throw(RuntimeError('db unavailable'))
        self.assertEqual(schedule_real_booking(self.req, admission=Admission(), ledger=ledger, calendar=cal), BookingState.PENDING_RECONCILIATION)
        self.assertEqual(cal.calls, 0)

    def test_unverified_event_never_confirms(self):
        cal = Calendar(existing="wrong-event")
        cal.verify_binding = lambda req, event_id: False
        self.assertEqual(schedule_real_booking(self.req, admission=Admission(), ledger=Ledger(), calendar=cal), BookingState.PENDING_RECONCILIATION)
        self.assertEqual(cal.calls, 0)

    def test_unavailable_binding_verification_never_confirms(self):
        cal = Calendar(existing="event")
        cal.verify_binding = lambda req, event_id: (_ for _ in ()).throw(TimeoutError())
        self.assertEqual(schedule_real_booking(self.req, admission=Admission(), ledger=Ledger(), calendar=cal), BookingState.PENDING_RECONCILIATION)


if __name__ == "__main__":
    unittest.main()
