"""Offline wire-contract tests. Fake Calendar is NOT provider validation."""
import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import re
import unittest
from unittest.mock import patch

from nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, CandidateRejected, HttpResponse,
    TestCalendarGrant, WriteIntent, WRITE_SCOPE,
)

NOW = datetime(2026, 10, 23, 15, tzinfo=timezone.utc)
TOKEN = "fixture-token-never-a-real-google-credential"


class FakeCalendar:
    def __init__(self):
        self.events = {}
        self.calls = []
        self.version = 0
        self.fail_after = None
        self.fail_before = None
        self.mutate_before_write = None
        self.bad_ack = False

    @property
    def writes(self):
        return [r for r in self.calls if r.method != "GET"]

    def __call__(self, request):
        self.calls.append(request)
        method = request.method
        if self.fail_before == method:
            raise TimeoutError("provider text containing " + TOKEN)
        if method == "POST":
            event_id = request.body["id"]
        else:
            event_id = request.url.split("?")[0].rsplit("/", 1)[1]
        if method == "GET":
            event = self.events.get(event_id)
            return HttpResponse(200, copy.deepcopy(event)) if event else HttpResponse(404)
        if self.mutate_before_write:
            callback, self.mutate_before_write = self.mutate_before_write, None
            callback(event_id)
        if method == "POST" and event_id in self.events:
            return HttpResponse(409)
        if method in {"PATCH", "DELETE"}:
            if event_id not in self.events:
                return HttpResponse(404)
            if request.headers["If-Match"] != self.events[event_id]["etag"]:
                return HttpResponse(412)
        self.version += 1
        if method == "DELETE":
            del self.events[event_id]
            result = HttpResponse(204)
        else:
            event = self.events.get(event_id, {})
            event.update(copy.deepcopy(request.body))
            event["etag"] = '"v%d"' % self.version
            self.events[event_id] = event
            result = HttpResponse(201 if method == "POST" else 200,
                                  copy.deepcopy(event))
        if self.fail_after == method:
            raise TimeoutError("lost acknowledgement " + TOKEN)
        if self.bad_ack:
            return HttpResponse(result.status, {"id": "wrong-resource"})
        return result


class CalendarCandidateTests(unittest.TestCase):
    def setUp(self):
        for name in ("socket.socket", "socket.create_connection"):
            patcher = patch(name, side_effect=AssertionError("Network forbidden"))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.now = NOW
        self.provider = FakeCalendar()
        self.grant = TestCalendarGrant("clinic-a", "test+calendar@example.invalid",
                                      "dentist-a", "unit-a", NOW + timedelta(hours=1),
                                      TOKEN, (WRITE_SCOPE,), True)
        self.intent = WriteIntent("clinic-a", self.grant.calendar_id, "dentist-a",
                                  "unit-a", "booking-a", "create-a", "create",
                                  NOW + timedelta(days=1),
                                  NOW + timedelta(days=1, minutes=30))
        self.guard_calls = []
        self.guard = lambda i: self.guard_calls.append(i) or True

    def candidate(self, grant=None, transport=None, guard=None):
        return CalendarWriteCandidate(grant or self.grant,
            transport=transport or self.provider, clock=lambda: self.now,
            prewrite_check=guard or self.guard)

    def create(self):
        result = self.candidate().attempt(self.intent)
        self.assertEqual(result.state, "applied")
        return result

    def move(self, etag):
        return replace(self.intent, operation="reschedule", operation_id="move-a",
                       start=self.intent.start + timedelta(hours=2),
                       end=self.intent.end + timedelta(hours=2), expected_etag=etag)

    def cancel(self, etag):
        return replace(self.intent, operation="cancel", operation_id="cancel-a",
                       expected_etag=etag)

    def test_full_create_reschedule_cancel_contract(self):
        created = self.create()
        moved = self.candidate().attempt(self.move(created.etag))
        self.assertEqual(moved.state, "applied")
        cancel = replace(self.move(created.etag), operation="cancel",
                         operation_id="cancel-a", expected_etag=moved.etag)
        cancelled = self.candidate().attempt(cancel)
        self.assertEqual(cancelled.state, "applied")
        self.assertFalse(self.provider.events)
        self.assertEqual([r.method for r in self.provider.writes], ["POST", "PATCH", "DELETE"])

    def test_exact_create_replay_after_new_adapter_has_one_write(self):
        self.create()
        replay = self.candidate().attempt(self.intent)
        self.assertEqual(replay.reason, "already_present")
        self.assertEqual(len(self.provider.writes), 1)

    def test_same_booking_changed_payload_is_conflict(self):
        self.create()
        result = self.candidate().attempt(replace(self.intent, end=self.intent.end + timedelta(minutes=10)))
        self.assertEqual(result.state, "conflict")
        self.assertEqual(len(self.provider.writes), 1)

    def test_lost_create_ack_reconciles_without_resending(self):
        self.provider.fail_after = "POST"
        result = self.create()
        self.assertEqual(result.reason, "reconciled")
        self.assertEqual(len(self.provider.writes), 1)

    def test_create_not_applied_and_timeout_remains_unknown(self):
        self.provider.fail_before = "POST"
        result = self.candidate().attempt(self.intent)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(self.provider.writes), 1)
        self.assertFalse(self.provider.events)

    def test_unknown_reconcile_never_writes(self):
        result = self.candidate().reconcile(self.intent)
        self.assertEqual(result.state, "unknown")
        self.assertEqual([r.method for r in self.provider.calls], ["GET"])

    def test_create_race_409_matching_operation_is_reconciled(self):
        def competitor(event_id):
            event = copy.deepcopy(self.provider.writes[-1].body)
            event["etag"] = '"competitor"'
            self.provider.events[event_id] = event
        self.provider.mutate_before_write = competitor
        result = self.create()
        self.assertEqual(result.reason, "reconciled")
        self.assertEqual(len(self.provider.events), 1)
        self.assertEqual(len(self.provider.writes), 1)

    def test_create_race_409_different_operation_is_conflict(self):
        def competitor(event_id):
            event = copy.deepcopy(self.provider.writes[-1].body)
            event["etag"] = '"competitor"'
            event["extendedProperties"]["private"]["nexusIntent"] = "other"
            self.provider.events[event_id] = event
        self.provider.mutate_before_write = competitor
        self.assertEqual(self.candidate().attempt(self.intent).state, "conflict")
        self.assertEqual(len(self.provider.writes), 1)

    def test_stale_etag_preflight_prevents_patch(self):
        self.create()
        self.assertEqual(self.candidate().attempt(self.move('"stale"')).state, "conflict")
        self.assertEqual(len(self.provider.writes), 1)

    def test_concurrent_edit_412_preserves_other_edit(self):
        first = self.create()
        def concurrent(event_id):
            self.provider.events[event_id]["etag"] = '"external-edit"'
        self.provider.mutate_before_write = concurrent
        result = self.candidate().attempt(self.move(first.etag))
        self.assertEqual(result.state, "conflict")
        self.assertEqual(self.provider.events[self.intent.event_id]["etag"], '"external-edit"')
        self.assertEqual(len(self.provider.writes), 2)

    def test_lost_patch_ack_reconciles_exact_operation(self):
        first = self.create()
        self.provider.fail_after = "PATCH"
        moved = self.candidate().attempt(self.move(first.etag))
        self.assertEqual((moved.state, moved.reason), ("applied", "reconciled"))
        self.assertEqual(len(self.provider.writes), 2)

    def test_patch_replay_does_not_apply_again(self):
        first = self.create()
        move = self.move(first.etag)
        self.candidate().attempt(move)
        result = self.candidate().attempt(move)
        self.assertEqual(result.reason, "already_present")
        self.assertEqual(len(self.provider.writes), 2)

    def test_lost_delete_ack_is_unknown_even_if_event_absent(self):
        first = self.create()
        self.provider.fail_after = "DELETE"
        result = self.candidate().attempt(self.cancel(first.etag))
        self.assertEqual((result.state, result.reason), ("unknown", "cancellation_needs_review"))
        self.assertFalse(self.provider.events)
        self.assertEqual(len(self.provider.writes), 2)

    def test_foreign_owner_blocks_delete(self):
        first = self.create()
        self.provider.events[first.event_id]["extendedProperties"]["private"]["nexusOwner"] = "foreign"
        result = self.candidate().attempt(self.cancel(first.etag))
        self.assertEqual(result.state, "conflict")
        self.assertEqual(len(self.provider.writes), 1)

    def test_attendees_or_recurrence_block_mutation(self):
        first = self.create()
        for key, value in (("attendees", [{"email": "fiction@example.invalid"}]),
                           ("recurrence", ["RRULE:FREQ=DAILY"]),
                           ("recurringEventId", "parent")):
            with self.subTest(key=key):
                event = self.provider.events[first.event_id]
                event[key] = value
                self.assertEqual(self.candidate().attempt(self.cancel(first.etag)).state, "conflict")
                del event[key]
        self.assertEqual(len(self.provider.writes), 1)

    def test_mutation_uses_exact_etag_and_no_notifications(self):
        first = self.create()
        self.candidate().attempt(self.move(first.etag))
        patch_request = self.provider.writes[-1]
        self.assertEqual(patch_request.headers["If-Match"], first.etag)
        self.assertTrue(patch_request.url.endswith("?sendUpdates=none"))
        self.assertNotIn("summary", patch_request.body)
        self.assertNotIn("attendees", patch_request.body)

    def test_calendar_is_percent_encoded_and_origin_fixed(self):
        self.create()
        self.assertTrue(self.provider.calls[0].url.startswith(
            "https://www.googleapis.com/calendar/v3/calendars/test%2Bcalendar%40example.invalid/events/"))

    def test_no_credential_in_repr_or_outcomes(self):
        self.provider.fail_before = "POST"
        result = self.candidate().attempt(self.intent)
        self.assertNotIn(TOKEN, repr(self.grant))
        self.assertNotIn(TOKEN, repr(result))
        self.assertNotIn(TOKEN, repr(self.provider.calls))

    def test_disabled_readonly_or_expired_grant_never_uses_transport(self):
        for grant in (replace(self.grant, enabled=False),
                      replace(self.grant, enabled=1),
                      replace(self.grant, scopes=(WRITE_SCOPE + ".readonly",)),
                      replace(self.grant, expires_at=NOW + timedelta(seconds=30))):
            with self.subTest(grant=repr(grant)):
                with self.assertRaises(CandidateRejected):
                    self.candidate(grant=grant).attempt(self.intent)
        self.assertFalse(self.provider.calls)

    def test_cross_tenant_professional_unit_calendar_never_uses_transport(self):
        for key in ("clinic_id", "professional_id", "unit_id", "calendar_id"):
            with self.subTest(key=key), self.assertRaises(CandidateRejected):
                self.candidate().attempt(replace(self.intent, **{key: "different"}))
        self.assertFalse(self.provider.calls)

    def test_invalid_times_and_etags_never_use_transport(self):
        invalid = [replace(self.intent, start=NOW.replace(tzinfo=None)),
                   replace(self.intent, end=self.intent.start),
                   replace(self.intent, expected_etag='"unexpected"'),
                   self.move("*"), self.move('W/"weak"'), self.move('"x\r\nheader"')]
        for intent in invalid:
            with self.subTest(intent=intent), self.assertRaises(CandidateRejected):
                self.candidate().attempt(intent)
        self.assertFalse(self.provider.calls)

    def test_primary_calendar_forbidden_even_when_grant_matches(self):
        grant = replace(self.grant, calendar_id="primary")
        intent = replace(self.intent, calendar_id="primary")
        with self.assertRaises(CandidateRejected):
            self.candidate(grant=grant).attempt(intent)
        self.assertFalse(self.provider.calls)

    def test_guard_denial_or_exception_never_writes(self):
        def broken(_):
            raise RuntimeError(TOKEN)
        for guard in (lambda _: False, lambda _: 1, broken):
            self.assertEqual(self.candidate(guard=guard).attempt(self.intent).state, "rejected")
        self.assertFalse(self.provider.writes)

    def test_expiry_during_guard_prevents_write(self):
        def delayed(_):
            self.now = self.grant.expires_at
            return True
        result = self.candidate(guard=delayed).attempt(self.intent)
        self.assertEqual(result.reason, "credential_expired_before_write")
        self.assertFalse(self.provider.writes)

    def test_provider_5xx_or_invalid_transport_preflight_never_writes(self):
        for response in (HttpResponse(503), HttpResponse(True), {}, None):
            calls = []
            def transport(request):
                calls.append(request)
                return response
            result = self.candidate(transport=transport).attempt(self.intent)
            self.assertEqual(result.state, "unknown")
            self.assertEqual([r.method for r in calls], ["GET"])

    def test_bad_success_ack_requires_matching_get(self):
        self.provider.bad_ack = True
        result = self.create()
        self.assertEqual(result.reason, "reconciled")
        self.assertEqual([r.method for r in self.provider.calls], ["GET", "POST", "GET"])

    def test_malformed_existing_events_not_accepted(self):
        first = self.create()
        base = copy.deepcopy(self.provider.events[first.event_id])
        for change in ({"etag": "unquoted"}, {"status": "cancelled"},
                       {"start": {}}, {"extendedProperties": None}, {"id": "wrong"}):
            with self.subTest(change=change):
                event = copy.deepcopy(base)
                event.update(change)
                self.provider.events[first.event_id] = event
                self.assertEqual(self.candidate().attempt(self.intent).state, "conflict")
        self.assertEqual(len(self.provider.writes), 1)

    def test_event_id_is_stable_scoped_and_valid_base32hex(self):
        self.assertRegex(self.intent.event_id, r"^[0-9a-v]{64}$")
        self.assertEqual(self.intent.event_id, self.move('"v1"').event_id)
        self.assertNotEqual(self.intent.event_id, replace(self.intent, clinic_id="clinic-b").event_id)
        self.assertNotEqual(self.intent.event_id, replace(self.intent, calendar_id="other").event_id)

    def test_same_instant_different_offset_reconciles(self):
        first = self.create()
        event = self.provider.events[first.event_id]
        zone = timezone(timedelta(hours=-3))
        event["start"]["dateTime"] = self.intent.start.astimezone(zone).isoformat()
        event["end"]["dateTime"] = self.intent.end.astimezone(zone).isoformat()
        self.assertEqual(self.candidate().reconcile(self.intent).state, "applied")

    def test_transparent_or_non_test_or_masked_guest_event_is_not_accepted(self):
        first = self.create()
        base = copy.deepcopy(self.provider.events[first.event_id])
        for change in ({"transparency": "transparent"}, {"eventType": "outOfOffice"},
                       {"attendeesOmitted": True}, {"summary": "Changed outside test"}):
            with self.subTest(change=change):
                event = copy.deepcopy(base)
                event.update(change)
                self.provider.events[first.event_id] = event
                self.assertEqual(self.candidate().reconcile(self.intent).state, "conflict")
        self.assertEqual(len(self.provider.writes), 1)

    def test_nonempty_delete_ack_does_not_confirm_cancellation(self):
        first = self.create()
        def malformed_ack(request):
            response = self.provider(request)
            if request.method == "DELETE":
                return HttpResponse(204, {"unexpected": True})
            return response
        result = self.candidate(transport=malformed_ack).attempt(self.cancel(first.etag))
        self.assertEqual(result.state, "unknown")

    def test_read_after_unknown_does_not_adopt_changed_operation(self):
        first = self.create()
        self.candidate().attempt(self.move(first.etag))
        result = self.candidate().reconcile(self.intent)
        self.assertEqual(result.state, "conflict")
        self.assertEqual(len(self.provider.writes), 2)

    def test_grant_expires_during_write_reconciliation_stays_unknown(self):
        def delayed(request):
            response = self.provider(request)
            if request.method == "POST":
                self.now = self.grant.expires_at
                raise TimeoutError("unknown outcome")
            return response
        result = self.candidate(transport=delayed).attempt(self.intent)
        self.assertEqual(result.state, "unknown")
        self.assertEqual([r.method for r in self.provider.calls], ["GET", "POST"])

    def test_provider_explicit_rejection_never_retries(self):
        for code in (400, 401, 403, 404, 410, 422):
            calls = []
            def reject(request):
                calls.append(request)
                return HttpResponse(404 if request.method == "GET" else code)
            result = self.candidate(transport=reject).attempt(self.intent)
            self.assertEqual(result.state, "rejected")
            self.assertEqual([r.method for r in calls], ["GET", "POST"])

    def test_cancel_with_old_interval_after_reschedule_is_conflict(self):
        first = self.create()
        moved = self.candidate().attempt(self.move(first.etag))
        result = self.candidate().attempt(self.cancel(moved.etag))
        self.assertEqual(result.state, "conflict")
        self.assertEqual(len(self.provider.writes), 2)


if __name__ == "__main__":
    unittest.main()
