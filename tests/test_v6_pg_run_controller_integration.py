"""Real disposable PostgreSQL START/STOP and calendar exclusivity tests.

All writes here target ONLY the named ephemeral GitHub Actions database.
No provider credentials, Render database, or live WhatsApp I/O.
"""
import os
import unittest
from datetime import datetime, timedelta, timezone

from scripts.v6_private_run_controller import V6RunController
from scripts.v6_pg_lifecycle import V6PgLifecycle

try:
    import psycopg
except ImportError:
    psycopg = None


@unittest.skipUnless(psycopg and os.environ.get("V6_TEST_DATABASE_DSN"),
                     "Exact disposable CI PostgreSQL required")
class V6PrivateRunControllerTests(unittest.TestCase):
    def setUp(self):
        dsn = os.environ["V6_TEST_DATABASE_DSN"]
        params = psycopg.conninfo.conninfo_to_dict(dsn)
        expected = dict(host="localhost", port="5432",
                        dbname="nexus_v6_ci", user="nexus_v6_ci")
        if any(params.get(k) != v for k, v in expected.items()):
            self.fail("Only disposable CI PostgreSQL may be modified")
        self.connect = lambda: psycopg.connect(
            dsn, autocommit=False, connect_timeout=5)
        with self.connect() as conn:
            conn.execute("""TRUNCATE nexus_v6_test.outbound_attempts, nexus_v6_test.offers, nexus_v6_test.leases,
                         nexus_v6_test.bookings, nexus_v6_test.runs""")
        self.run_id = "nia-v6-run-controller-ci01"
        self.clinic = "ci-clinic"
        self.calendar = "ci-calendar-exclusive"
        self.start_ok = [True]
        self.stop_ok = [True]
        self.controller = V6RunController(
            self.connect, run_id=self.run_id, clinic_id=self.clinic,
            calendar_id=self.calendar,
            operator_start_authority=lambda binding: (
                self.start_ok[0] and binding == (
                    self.run_id, self.clinic, self.calendar)),
            operator_stop_authority=lambda binding: (
                self.stop_ok[0] and binding == (
                    self.run_id, self.clinic, self.calendar)))
        self.lifecycle = V6PgLifecycle(self.connect)

    def insert_ready(self, *, run_id=None, consent=False, exclusive=False,
                     close_offset=15):
        name = run_id or self.run_id
        now = datetime.now(timezone.utc)
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.runs (
                run_id,clinic_id,calendar_id,opens_at,closes_at,
                authority_until,fence_state,relay_enabled,
                consent_current,calendar_exclusive
            ) VALUES (%s,%s,%s,%s,%s,%s,'READY',FALSE,%s,%s)""",
                (name, self.clinic, self.calendar, now-timedelta(minutes=1),
                 now+timedelta(minutes=close_offset),
                 now+timedelta(hours=2), consent, exclusive))

    def status(self):
        with self.connect() as conn:
            return conn.execute("""SELECT fence_state,relay_enabled FROM
                 nexus_v6_test.runs WHERE run_id=%s""",
                (self.run_id,)).fetchone()

    def test_missing_run_denied_without_implicit_creation(self):
        self.assertEqual(self.controller.start_once(), "DENIED")
        with self.connect() as conn:
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM nexus_v6_test.runs").fetchone()[0], 0)

    def test_prepared_but_unconsented_run_stays_safe(self):
        self.insert_ready()
        self.assertEqual(self.controller.start_once(), "DENIED")
        self.assertEqual(self.status(), ("READY", False))
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs
                SET consent_current=TRUE WHERE run_id=%s""", (self.run_id,))
        self.assertEqual(self.controller.start_once(), "DENIED")
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs
                SET calendar_exclusive=TRUE WHERE run_id=%s""",
                (self.run_id,))
        self.start_ok[0] = False
        self.assertEqual(self.controller.start_once(), "DENIED")
        self.assertEqual(self.status(), ("READY", False))
        self.start_ok[0] = True
        self.assertEqual(self.controller.start_once(), "STARTED")
        self.assertEqual(self.status(), ("RUNNING", True))
        self.assertEqual(self.controller.start_once(), "ALREADY_RUNNING")

    def test_revoked_operator_cannot_start(self):
        self.insert_ready(consent=True, exclusive=True)
        self.start_ok[0] = False
        self.assertEqual(self.controller.start_once(), "DENIED")
        self.assertEqual(self.status(), ("READY", False))

    def test_start_authority_revoked_between_preflight_and_lock(self):
        self.insert_ready(consent=True, exclusive=True)
        approvals = iter((True, False))
        self.controller._start_authority = lambda _: next(approvals)
        self.assertEqual(self.controller.start_once(), "DENIED")
        self.assertEqual(self.status(), ("READY", False))
        with self.connect() as conn:
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM nexus_v6_test.bookings").fetchone()[0], 0)

    def test_stop_authority_revoked_between_preflight_and_lock(self):
        self.insert_ready(consent=True, exclusive=True)
        self.assertEqual(self.controller.start_once(), "STARTED")
        approvals = iter((True, False))
        self.controller._stop_authority = lambda _: next(approvals)
        self.assertEqual(self.controller.hold_once(), "DENIED")
        self.assertEqual(self.status(), ("RUNNING", True))
        # A later authorized STOP still operates normally.
        self.controller._stop_authority = lambda _: True
        self.assertEqual(self.controller.hold_once(), "HELD")
        self.assertEqual(self.status(), ("HOLD", False))

    def test_expires_before_two_minute_safety_margin(self):
        self.insert_ready(consent=True, exclusive=True, close_offset=1)
        self.assertEqual(self.controller.start_once(), "DENIED")
        self.assertEqual(self.status(), ("READY", False))

    def test_oversized_window_is_not_started(self):
        self.insert_ready(consent=True, exclusive=True, close_offset=90)
        self.assertEqual(self.controller.start_once(), "DENIED")
        self.assertEqual(self.status(), ("READY", False))

    def test_oversized_authority_horizon_is_not_started(self):
        self.insert_ready(consent=True, exclusive=True)
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs
                SET authority_until=CLOCK_TIMESTAMP()+INTERVAL '4 hours'
                WHERE run_id=%s""", (self.run_id,))
        self.assertEqual(self.controller.start_once(), "DENIED")
        self.assertEqual(self.status(), ("READY", False))

    def test_hold_and_close_then_new_run_may_use_calendar(self):
        self.insert_ready(consent=True, exclusive=True)
        self.assertEqual(self.controller.start_once(), "STARTED")
        self.stop_ok[0] = False
        self.assertEqual(self.controller.hold_once(), "DENIED")
        self.assertEqual(self.status(), ("RUNNING", True))
        self.stop_ok[0] = True
        self.assertEqual(self.controller.hold_once(), "HELD")
        self.assertEqual(self.controller.hold_once(), "ALREADY_HELD")
        self.assertEqual(self.status(), ("HOLD", False))
        self.assertTrue(self.lifecycle.close_empty_once(self.run_id))
        self.assertEqual(self.status(), ("CLOSED", False))
        self.insert_ready(run_id="nia-v6-fresh-run-ci01")

    def test_duplicate_calendar_blocked_before_unknown_is_reconciled(self):
        self.insert_ready(consent=True, exclusive=True)
        with self.assertRaises(psycopg.errors.UniqueViolation):
            self.insert_ready(run_id="nia-v6-conflicting-ci01")
        self.assertEqual(self.controller.start_once(), "STARTED")
        self.assertEqual(self.controller.hold_once(), "HELD")
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.bookings
                (run_id,clinic_id,calendar_id,operation_ref,slot_id,
                 state,write_attempted_at)
                VALUES (%s,%s,%s,'pending-create','slot-pending',
                  'WRITE_ATTEMPTED',CLOCK_TIMESTAMP())""",
                (self.run_id,self.clinic,self.calendar))
        self.assertFalse(self.lifecycle.close_resolved_once(self.run_id))
        with self.assertRaises(psycopg.errors.UniqueViolation):
            self.insert_ready(run_id="nia-v6-conflicting-ci01")

    def test_runtime_role_cannot_start_stop_or_mutate_run_authority(self):
        """Runtime role is not a privileged START/STOP or consent actor."""
        self.insert_ready(consent=True, exclusive=True)

        def runtime_connect():
            conn = self.connect()
            conn.execute("SET ROLE nexus_v6_runtime")
            return conn

        runtime_controller = V6RunController(
            runtime_connect, run_id=self.run_id, clinic_id=self.clinic,
            calendar_id=self.calendar,
            operator_start_authority=lambda binding: True,
            operator_stop_authority=lambda binding: True,
        )
        # Even a mistaken injected True authority cannot upgrade the
        # unprivileged runtime database role into an operator/consent owner.
        self.assertEqual(runtime_controller.start_once(), "DENIED")
        self.assertEqual(runtime_controller.hold_once(), "DENIED")
        self.assertEqual(self.status(), ("READY", False))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with runtime_connect() as conn:
                conn.execute("""UPDATE nexus_v6_test.runs
                    SET consent_current=FALSE,
                        fence_state='RUNNING', relay_enabled=TRUE
                    WHERE run_id=%s""", (self.run_id,))
        self.assertEqual(self.status(), ("READY", False))
        # The explicitly privileged controller still can start after
        # independent operator approval; the runtime never can.
        self.assertEqual(self.controller.start_once(), "STARTED")
        self.assertEqual(self.status(), ("RUNNING", True))

    def test_expired_prior_offer_blocks_rearmed_ready_run(self):
        """Administrative READY reset must not resurrect a used offer."""
        self.insert_ready(consent=True, exclusive=True)
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.offers
                (run_id,clinic_id,sender_digest,offer_ref,expires_at,options_json)
                VALUES (%s,%s,%s,'ci-stale-offer',
                        CLOCK_TIMESTAMP()-INTERVAL '5 minutes','[]'::jsonb)""",
                (self.run_id, self.clinic, "a" * 64))
        self.assertEqual(self.controller.start_once(), "DENIED")
        self.assertEqual(self.status(), ("READY", False))

    def test_prior_unknown_meta_outbound_blocks_rearmed_ready_run(self):
        """Preserve unknown provider result; never reactivate same run."""
        self.insert_ready(consent=True, exclusive=True)
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.offers
                (run_id,clinic_id,sender_digest,offer_ref,expires_at,options_json)
                VALUES (%s,%s,%s,'ci-outbound-offer',
                        CLOCK_TIMESTAMP()+INTERVAL '5 minutes','[]'::jsonb)""",
                (self.run_id, self.clinic, "a" * 64))
            conn.execute("""INSERT INTO nexus_v6_test.outbound_attempts
                (run_id,clinic_id,sender_digest,offer_ref,message_ref,
                 menu_kind,payload_digest,state)
                VALUES (%s,%s,%s,'ci-outbound-offer','ci-unknown-send',
                        'SLOT',%s,'UNKNOWN')""",
                (self.run_id, self.clinic, "a" * 64, "b" * 64))
        self.assertEqual(self.controller.start_once(), "DENIED")
        self.assertEqual(self.status(), ("READY", False))
        with self.connect() as conn:
            self.assertEqual(conn.execute("""SELECT state FROM
                nexus_v6_test.outbound_attempts WHERE run_id=%s""",
                (self.run_id,)).fetchone()[0], "UNKNOWN")

    def test_released_lease_marks_run_as_used(self):
        """Even a released provider lease forbids rearming a used run."""
        self.insert_ready(consent=True, exclusive=True)
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.leases
                (run_id,lease_ref,state,released_at)
                VALUES (%s,'ci-old-lease','RELEASED',CLOCK_TIMESTAMP())""",
                (self.run_id,))
        self.assertEqual(self.controller.start_once(), "DENIED")
        self.assertEqual(self.status(), ("READY", False))

    def test_active_lease_prevents_start(self):
        self.insert_ready(consent=True, exclusive=True)
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.leases
                (run_id,lease_ref,state) VALUES
                (%s,'ci-stray-lease','ACTIVE')""", (self.run_id,))
        self.assertEqual(self.controller.start_once(), "DENIED")
        self.assertEqual(self.status(), ("READY", False))


if __name__ == "__main__":
    unittest.main()
