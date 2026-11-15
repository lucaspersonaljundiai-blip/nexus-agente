"""No network: prove V6 bridge reuses existing CalendarWriteCandidate."""
import unittest
from datetime import datetime, timedelta, timezone

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, HttpResponse, TestCalendarGrant, WriteIntent, WRITE_SCOPE,
)
from scripts.v6_calendar_candidate_adapter import V6CalendarCandidateAdapter
from scripts.v6_independent_booking import Request


class FakeGoogle:
    def __init__(self, intent):
        self.intent = intent
        self.event = None
        self.get_status = None
        self.posts = 0

    def __call__(self, request):
        if request.method == "GET":
            if self.get_status is not None:
                return HttpResponse(self.get_status)
            return HttpResponse(200, self.event) if self.event else HttpResponse(404)
        if request.method == "POST":
            self.posts += 1
            self.event = {
                "id": self.intent.event_id,
                "etag": '"v1"',
                "summary": "NEXUS - TESTE FICTICIO",
                "status": "confirmed",
                "transparency": "opaque",
                "extendedProperties": {"private": {
                    "nexusOwner": self.intent.owner,
                    "nexusIntent": self.intent.fingerprint,
                }},
                "start": {"dateTime": self.intent.start.isoformat()},
                "end": {"dateTime": self.intent.end.isoformat()},
            }
            return HttpResponse(201, self.event)
        raise AssertionError("Unexpected provider method")


class V6CalendarBridgeTests(unittest.TestCase):
    LEASE = "v6-io-" + "a" * 48

    def setUp(self):
        self.now = datetime(2026, 11, 15, 21, tzinfo=timezone.utc)
        self.req = Request("nia-v6-test-001", "test-clinic", "op-01", "slot-01")
        self.intent = WriteIntent(
            self.req.clinic_id, "v6test@example.com",
            "professional-01", "unit-01",
            self.req.run_id + ":" + self.req.operation_ref,
            self.req.operation_ref, "create",
            self.now + timedelta(hours=2), self.now + timedelta(hours=2, minutes=30))
        self.google = FakeGoogle(self.intent)
        grant = TestCalendarGrant(
            self.req.clinic_id, self.intent.calendar_id,
            self.intent.professional_id, self.intent.unit_id,
            self.now + timedelta(minutes=45), "fake-credential-for-local-tests-only",
            (WRITE_SCOPE,), True)
        self.candidate = CalendarWriteCandidate(
            grant, transport=self.google, clock=lambda: self.now,
            prewrite_check=lambda intent: intent == self.intent)
        self.bridge = V6CalendarCandidateAdapter(
            self.candidate, lambda req: self.intent,
            lease_check=lambda req, lease: req == self.req and lease == self.LEASE,
            enabled=True)

    def test_absent_then_create_then_independent_readback(self):
        self.assertEqual(self.bridge.lookup_operation(self.req), ("ABSENT_VERIFIED", None))
        event_id = self.bridge.create_once(self.req, self.LEASE)
        self.assertEqual(event_id, self.intent.event_id)
        self.assertEqual(self.google.posts, 1)
        self.assertTrue(self.bridge.verify_operation(self.req, event_id))
        self.assertEqual(self.bridge.lookup_operation(self.req),
                         ("FOUND", self.intent.event_id))

    def test_repeated_create_does_not_repeat_post(self):
        self.assertEqual(self.bridge.create_once(self.req, self.LEASE), self.intent.event_id)
        self.assertEqual(self.bridge.create_once(self.req, self.LEASE), self.intent.event_id)
        self.assertEqual(self.google.posts, 1)

    def test_failed_read_never_enables_write(self):
        self.google.get_status = 403
        self.assertEqual(self.bridge.lookup_operation(self.req), ("UNKNOWN", None))
        self.assertIsNone(self.bridge.create_once(self.req, self.LEASE))
        self.assertEqual(self.google.posts, 0)

    def test_wrong_event_owner_never_confirms(self):
        self.bridge.create_once(self.req, self.LEASE)
        self.google.event["extendedProperties"]["private"]["nexusOwner"] = "wrong"
        self.assertEqual(self.bridge.lookup_operation(self.req), ("UNKNOWN", None))
        self.assertFalse(self.bridge.verify_operation(self.req, self.intent.event_id))
        self.assertIsNone(self.bridge.create_once(self.req, self.LEASE))
        self.assertEqual(self.google.posts, 1)

    def test_mapping_mismatch_denied(self):
        wrong = WriteIntent(
            self.intent.clinic_id, self.intent.calendar_id,
            self.intent.professional_id, self.intent.unit_id,
            "unrelated-booking", self.intent.operation_id,
            self.intent.operation, self.intent.start, self.intent.end)
        bridge = V6CalendarCandidateAdapter(
            self.candidate, lambda req: wrong,
            lease_check=lambda req, lease: True, enabled=True)
        self.assertEqual(bridge.lookup_operation(self.req), ("UNKNOWN", None))
        self.assertIsNone(bridge.create_once(self.req, self.LEASE))
        self.assertEqual(self.google.posts, 0)

    def test_missing_or_wrong_lease_does_not_post(self):
        self.assertIsNone(self.bridge.create_once(self.req, None))
        self.assertIsNone(self.bridge.create_once(self.req, "v6-io-" + "b" * 48))
        self.assertEqual(self.google.posts, 0)

    def test_revocation_between_google_get_and_post_fails_closed(self):
        allowed = [True]
        original_transport = self.candidate.transport

        def revoke_on_get(request):
            result = original_transport(request)
            if request.method == "GET":
                allowed[0] = False
            return result

        from nexus_integrado.nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate
        candidate = CalendarWriteCandidate(
            self.candidate.grant, transport=revoke_on_get,
            clock=self.candidate.clock, prewrite_check=lambda intent: True)
        bridge = V6CalendarCandidateAdapter(
            candidate, lambda req: self.intent,
            lease_check=lambda req, lease: allowed[0] and lease == self.LEASE,
            enabled=True)
        self.assertIsNone(bridge.create_once(self.req, self.LEASE))
        self.assertEqual(self.google.posts, 0)

    def test_disabled_by_default(self):
        bridge = V6CalendarCandidateAdapter(self.candidate, lambda req: self.intent)
        self.assertEqual(bridge.lookup_operation(self.req), ("UNKNOWN", None))
        self.assertIsNone(bridge.create_once(self.req, self.LEASE))
        self.assertEqual(self.google.posts, 0)


if __name__ == "__main__":
    unittest.main()
