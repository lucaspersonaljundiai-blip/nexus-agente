import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from scripts.v6_independent_gate import V6WriteGate
from scripts.v6_independent_booking import Request, Outcome, execute


class Admission:
    def __init__(self, allowed=True): self.allowed = allowed
    def authorize_under_lock(self, req): return self.allowed


class Ledger:
    def __init__(self, state="CLAIMED", write=True, confirm=True):
        self.state, self.write, self.confirm = state, write, confirm
        self.attempts = 0
    def claim_once(self, req): return self.state
    def mark_write_attempt_once(self, req):
        self.attempts += 1
        return self.write
    def confirm_once(self, req, event_id): return self.confirm

    @contextmanager
    def provider_lease(self, req):
        if not getattr(self, "lease_allowed", True):
            raise PermissionError("Synthetic lease denied")
        yield "test-lease"

    def provider_lease_active_under_lock(self, req, lease_ref):
        return lease_ref == "test-lease" and getattr(self, "lease_valid", True)


class Calendar:
    def __init__(self, lookup=("ABSENT_VERIFIED", None), verify=True, creation="event-1"):
        self.result, self.verify, self.creation = lookup, verify, creation
        self.writes = 0
    def lookup_operation(self, req): return self.result
    def verify_operation(self, req, event_id): return self.verify
    def create_once(self, req, lease_ref):
        if lease_ref != "test-lease":
            raise PermissionError("Wrong synthetic provider lease")
        self.writes += 1
        return self.creation


class V6BookingTests(unittest.TestCase):
    def setUp(self):
        now = datetime(2026, 11, 15, 21, tzinfo=timezone.utc)
        self.gate = V6WriteGate(now, now-timedelta(minutes=1), now+timedelta(minutes=10),
            now+timedelta(hours=1), "nia-v6-test-001", "test-calendar-id",
            "nexus_v6_test", True, True, True, True)
        self.req = Request("nia-v6-test-001", "test-clinic", "op-1", "slot-1")

    def run_booking(self, ledger=None, calendar=None, admission=None):
        ledger = ledger or Ledger()
        calendar = calendar or Calendar()
        return execute(self.req, self.gate, admission=admission or Admission(), ledger=ledger, calendar=calendar), ledger, calendar

    def test_first_write_confirmed(self):
        result, ledger, cal = self.run_booking()
        self.assertEqual(result, Outcome.CONFIRMED)
        self.assertEqual((ledger.attempts, cal.writes), (1, 1))

    def test_uncertain_lookup_never_writes(self):
        result, ledger, cal = self.run_booking(calendar=Calendar(lookup=("UNKNOWN", None)))
        self.assertEqual(result, Outcome.PENDING)
        self.assertEqual(cal.writes, 0)

    def test_confirmed_requires_verified_remote_event(self):
        result, _, cal = self.run_booking(ledger=Ledger(state="CONFIRMED"), calendar=Calendar(lookup=("UNKNOWN", None)))
        self.assertEqual(result, Outcome.PENDING)
        self.assertEqual(cal.writes, 0)

    def test_duplicate_claim_does_not_write_again(self):
        result, _, cal = self.run_booking(ledger=Ledger(state="ALREADY_CLAIMED"))
        self.assertEqual(result, Outcome.PENDING)
        self.assertEqual(cal.writes, 0)

    def test_found_event_confirms_without_creating(self):
        result, _, cal = self.run_booking(calendar=Calendar(lookup=("FOUND", "ev1")))
        self.assertEqual(result, Outcome.CONFIRMED)
        self.assertEqual(cal.writes, 0)

    def test_failure_to_mark_write_prevents_create(self):
        result, _, cal = self.run_booking(ledger=Ledger(write=False))
        self.assertEqual(result, Outcome.PENDING)
        self.assertEqual(cal.writes, 0)

    def test_relay_off_denies_booking(self):
        from dataclasses import replace
        cal = Calendar()
        result, _, cal = self.run_booking(calendar=cal)
        self.assertEqual(result, Outcome.CONFIRMED)
        class FailOnClaim:
            def claim_once(self, req): raise AssertionError("No claim on relay OFF")
        result = execute(self.req, replace(self.gate, relay_on_verified=False),
                         admission=Admission(), ledger=FailOnClaim(), calendar=cal)
        self.assertEqual(result, Outcome.DENIED)
        self.assertEqual(cal.writes, 1)

    def test_expired_write_denied(self):
        from dataclasses import replace
        class FailOnClaim:
            def claim_once(self, req): raise AssertionError("No claim after expiry")
        result = execute(self.req, replace(self.gate, now=self.gate.closes_at),
                         admission=Admission(), ledger=FailOnClaim(), calendar=Calendar())
        self.assertEqual(result, Outcome.DENIED)

    def test_write_authorization_rechecked_after_read(self):
        class RevokedAfterFirstCheck:
            def __init__(self): self.checks = 0
            def authorize_under_lock(self, req):
                self.checks += 1
                return self.checks == 1
        cal = Calendar()
        result, ledger, _ = self.run_booking(calendar=cal, admission=RevokedAfterFirstCheck())
        self.assertEqual(result, Outcome.PENDING)
        self.assertEqual(ledger.attempts, 1)
        self.assertEqual(cal.writes, 0)

    def test_missing_provider_lease_blocks_google_io(self):
        class NoLeaseLedger(Ledger):
            def provider_lease(self, req):
                raise PermissionError("Test provider lease unavailable")
        cal = Calendar()
        result, _, _ = self.run_booking(ledger=NoLeaseLedger(), calendar=cal)
        self.assertEqual(result, Outcome.PENDING)
        self.assertEqual(cal.writes, 0)

    def test_revoked_provider_lease_blocks_post(self):
        ledger = Ledger()
        ledger.lease_valid = False
        cal = Calendar()
        result, _, _ = self.run_booking(ledger=ledger, calendar=cal)
        self.assertEqual(result, Outcome.PENDING)
        self.assertEqual(cal.writes, 0)

    def test_unauthorized_does_not_claim(self):
        class NoClaimLedger:
            def claim_once(self, req): raise AssertionError("should not claim")
        cal = Calendar()
        self.assertEqual(execute(self.req, self.gate, admission=Admission(False), ledger=NoClaimLedger(), calendar=cal), Outcome.DENIED)
        self.assertEqual(cal.writes, 0)


if __name__ == "__main__":
    unittest.main()
