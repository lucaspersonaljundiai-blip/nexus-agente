"""Disposable PostgreSQL + fake Google API, no WhatsApp or external network.

Verifies the actual V6 orchestrator + durable PostgreSQL ledger +
existing CalendarWriteCandidate transport contract in one integration flow.
"""
import os
import unittest
from datetime import datetime, timedelta, timezone

from scripts.v6_calendar_candidate_adapter import V6CalendarCandidateAdapter
from scripts.v6_independent_booking import Request, Outcome, execute
from scripts.v6_independent_gate import V6WriteGate
from scripts.v6_pg_ledger import V6PgStore
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, HttpResponse, TestCalendarGrant, WriteIntent, WRITE_SCOPE,
)

try:
    import psycopg
except ImportError:
    psycopg = None


class FakeGoogleTransport:
    def __init__(self, intent):
        self.intent = intent
        self.event = None
        self.status_override = None
        self.posts = 0
        self.assert_durable_lease = None
        self.provider_lease_checks = 0

    def __call__(self, request):
        if self.assert_durable_lease is not None:
            self.assert_durable_lease()
            self.provider_lease_checks += 1
        if request.method == "GET":
            if self.status_override is not None:
                return HttpResponse(self.status_override)
            return HttpResponse(200, self.event) if self.event else HttpResponse(404)
        if request.method == "POST":
            self.posts += 1
            i = self.intent
            self.event = {
                "id": i.event_id, "etag": '"v1"',
                "summary": "NEXUS - TESTE FICTICIO",
                "status": "confirmed", "transparency": "opaque",
                "extendedProperties": {"private": {
                    "nexusOwner": i.owner, "nexusIntent": i.fingerprint}},
                "start": {"dateTime": i.start.isoformat()},
                "end": {"dateTime": i.end.isoformat()},
            }
            return HttpResponse(201, self.event)
        raise AssertionError("Unapproved provider method")


@unittest.skipUnless(psycopg and os.environ.get("V6_TEST_DATABASE_DSN"),
                     "Disposable PostgreSQL required")
class V6PgCalendarIntegrationTests(unittest.TestCase):
    def setUp(self):
        dsn = os.environ["V6_TEST_DATABASE_DSN"]
        params = psycopg.conninfo.conninfo_to_dict(dsn)
        if any(params.get(k) != v for k, v in {
            "host": "localhost", "port": "5432",
            "dbname": "nexus_v6_ci", "user": "nexus_v6_ci",
        }.items()):
            self.fail("CI database identity mismatch")
        self.connect = lambda: psycopg.connect(
            dsn, autocommit=False, connect_timeout=5)
        self.connect_runtime = lambda: psycopg.connect(
            dsn, autocommit=False, connect_timeout=5,
            options="-c role=nexus_v6_runtime")
        with self.connect() as conn:
            conn.execute("TRUNCATE nexus_v6_test.outbound_attempts, nexus_v6_test.offers, nexus_v6_test.leases, nexus_v6_test.bookings, nexus_v6_test.runs")
        self.req = Request("nia-v6-booking-ci01", "ci-clinic", "ci-operation-1", "ci-slot-1")
        self.calendar_id = "ci-calendar@example.com"
        now = datetime.now(timezone.utc)
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.runs
                (run_id,clinic_id,calendar_id,opens_at,closes_at,
                 authority_until,fence_state,relay_enabled,
                 consent_current,calendar_exclusive)
                VALUES (%s,%s,%s,%s,%s,%s,'RUNNING',TRUE,TRUE,TRUE)""",
                (self.req.run_id, self.req.clinic_id, self.calendar_id,
                 now-timedelta(minutes=1), now+timedelta(minutes=20),
                 now+timedelta(hours=1)))
        self.gate = V6WriteGate(
            now, now-timedelta(minutes=1), now+timedelta(minutes=20),
            now+timedelta(hours=1), self.req.run_id, self.calendar_id,
            "nexus_v6_test", True, True, True, True)
        self.store = V6PgStore(self.connect_runtime, run_id=self.req.run_id,
                               clinic_id=self.req.clinic_id,
                               calendar_id=self.calendar_id)
        self.intent = WriteIntent(
            self.req.clinic_id, self.calendar_id,
            "ci-professional", "ci-unit",
            self.req.run_id + ":" + self.req.operation_ref,
            self.req.operation_ref, "create",
            now+timedelta(days=1), now+timedelta(days=1, minutes=30))
        self.google = FakeGoogleTransport(self.intent)
        def require_active_lease():
            with self.connect() as conn:
                active = conn.execute("""SELECT count(*) FROM nexus_v6_test.leases
                      WHERE run_id=%s AND state='ACTIVE'""",
                      (self.req.run_id,)).fetchone()[0]
            if active != 1:
                raise AssertionError("Provider request without one durable lease")
        self.google.assert_durable_lease = require_active_lease
        grant = TestCalendarGrant(
            self.req.clinic_id, self.calendar_id,
            self.intent.professional_id, self.intent.unit_id,
            now+timedelta(minutes=50), "fake-token-local-postgres-test-only",
            (WRITE_SCOPE,), True)
        # CI-only prewrite check; real runtime MUST use a durable provider lease
        # and independently verified current OAuth consent.
        candidate = CalendarWriteCandidate(
            grant, transport=self.google, clock=lambda: now,
            prewrite_check=lambda intent: self.store.authorize_under_lock(self.req))
        self.calendar = V6CalendarCandidateAdapter(
            candidate, lambda req: self.intent,
            lease_check=self.store.provider_lease_active_under_lock,
            enabled=True)

    def test_confirmed_booking_persists_and_retry_is_read_only(self):
        first = execute(self.req, self.gate, admission=self.store,
                        ledger=self.store, calendar=self.calendar)
        self.assertEqual(first, Outcome.CONFIRMED)
        self.assertEqual(self.google.posts, 1)
        self.assertGreaterEqual(self.google.provider_lease_checks, 2)
        with self.connect() as conn:
            lease_rows = conn.execute("""SELECT state, released_at
                FROM nexus_v6_test.leases WHERE run_id=%s""",
                (self.req.run_id,)).fetchall()
        self.assertEqual(len(lease_rows), 1)
        self.assertEqual(lease_rows[0][0], "RELEASED")
        self.assertIsNotNone(lease_rows[0][1])
        with self.connect() as conn:
            row = conn.execute("""SELECT state,event_id,write_attempted_at
                 FROM nexus_v6_test.bookings
                 WHERE run_id=%s AND operation_ref=%s""",
                 (self.req.run_id, self.req.operation_ref)).fetchone()
        self.assertEqual(row[:2], ("CONFIRMED", self.intent.event_id))
        self.assertIsNotNone(row[2])
        second = execute(self.req, self.gate, admission=self.store,
                         ledger=self.store, calendar=self.calendar)
        self.assertEqual(second, Outcome.CONFIRMED)
        self.assertEqual(self.google.posts, 1)

    def test_relay_revoked_during_second_google_get_blocks_post(self):
        # The first GET is in the V6 lookup; the second is Candidate's
        # immediate prewrite GET. Revoke the live run between GET and POST.
        original = self.google.__call__
        seen = [0]

        def revoke_during_get(request):
            result = original(request)
            if request.method == "GET":
                seen[0] += 1
                if seen[0] == 2:
                    with self.connect() as conn:
                        conn.execute("""UPDATE nexus_v6_test.runs
                            SET relay_enabled=FALSE WHERE run_id=%s""",
                                     (self.req.run_id,))
            return result

        candidate = self.calendar._candidate
        candidate.transport = revoke_during_get
        result = execute(self.req, self.gate, admission=self.store,
                         ledger=self.store, calendar=self.calendar)
        self.assertEqual(result, Outcome.PENDING)
        self.assertEqual(self.google.posts, 0)
        self.assertEqual(seen[0], 2)
        with self.connect() as conn:
            row = conn.execute("""SELECT state FROM nexus_v6_test.bookings
                 WHERE run_id=%s AND operation_ref=%s""",
                               (self.req.run_id, self.req.operation_ref)).fetchone()
        self.assertEqual(row, ("WRITE_ATTEMPTED",))

    def test_uncertain_google_read_never_attempts_write(self):
        self.google.status_override = 403
        result = execute(self.req, self.gate, admission=self.store,
                         ledger=self.store, calendar=self.calendar)
        self.assertEqual(result, Outcome.PENDING)
        self.assertEqual(self.google.posts, 0)
        with self.connect() as conn:
            row = conn.execute("""SELECT state,write_attempted_at
                 FROM nexus_v6_test.bookings
                 WHERE run_id=%s AND operation_ref=%s""",
                 (self.req.run_id, self.req.operation_ref)).fetchone()
        self.assertEqual(row, ("CLAIMED", None))


if __name__ == "__main__":
    unittest.main()
