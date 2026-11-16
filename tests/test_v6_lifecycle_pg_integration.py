"""PostgreSQL lifecycle checks. Only the disposable GitHub Actions database."""
import os
import unittest
from datetime import datetime, timedelta, timezone

from scripts.v6_pg_lifecycle import V6PgLifecycle

try:
    import psycopg
except ImportError:
    psycopg = None


@unittest.skipUnless(psycopg and os.environ.get("V6_TEST_DATABASE_DSN"),
                     "Disposable CI PostgreSQL required")
class V6LifecycleIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.dsn = os.environ["V6_TEST_DATABASE_DSN"]
        params = psycopg.conninfo.conninfo_to_dict(self.dsn)
        if any(params.get(k) != v for k, v in {
            "host": "localhost", "port": "5432", "dbname": "nexus_v6_ci",
            "user": "nexus_v6_ci",
        }.items()):
            self.fail("Only the disposable CI PostgreSQL is permitted")
        self.connect = lambda: psycopg.connect(self.dsn, autocommit=False,
                                                connect_timeout=5)
        self.run_id = "nia-v6-lifecycle-ci01"
        with self.connect() as conn:
            conn.execute("TRUNCATE nexus_v6_test.outbound_attempts, nexus_v6_test.offers, nexus_v6_test.leases, nexus_v6_test.bookings, nexus_v6_test.runs")
        self.manager = V6PgLifecycle(self.connect)

    def insert_run(self, *, expired=True):
        now = datetime.now(timezone.utc)
        opens = now - timedelta(minutes=20)
        closes = now - timedelta(minutes=1) if expired else now + timedelta(minutes=20)
        authority = now + timedelta(hours=2)
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.runs
                (run_id,clinic_id,calendar_id,opens_at,closes_at,authority_until,
                 fence_state,relay_enabled,consent_current,calendar_exclusive)
                VALUES (%s,'ci-clinic','ci-calendar',%s,%s,%s,
                        'RUNNING',TRUE,TRUE,TRUE)""",
                (self.run_id, opens, closes, authority))

    def test_expired_empty_run_closes_atomically(self):
        self.insert_run()
        self.assertTrue(self.manager.expire_once(self.run_id))
        self.assertFalse(self.manager.expire_once(self.run_id))
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "HOLD")
        self.assertFalse(self.manager.status(self.run_id)["relay_enabled"])
        self.assertTrue(self.manager.close_empty_once(self.run_id))
        self.assertFalse(self.manager.close_empty_once(self.run_id))
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "CLOSED")

    def test_used_run_remains_held_for_reconciliation(self):
        self.insert_run()
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.bookings
                (run_id,clinic_id,calendar_id,operation_ref,slot_id,state,
                 write_attempted_at)
                VALUES (%s,'ci-clinic','ci-calendar','ci-op','ci-slot',
                        'WRITE_ATTEMPTED',CLOCK_TIMESTAMP())""", (self.run_id,))
        self.assertTrue(self.manager.expire_once(self.run_id))
        self.assertFalse(self.manager.close_empty_once(self.run_id))
        self.assertEqual(self.manager.status(self.run_id), {
            "fence_state": "HOLD", "relay_enabled": False,
            "booking_count": 1, "unresolved_operations": 1,
            "outbound_attempts": 0, "outbound_unresolved": 0,
        })

    def insert_outbound_attempt(self, state="ATTEMPTED"):
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.offers (
                run_id,clinic_id,sender_digest,offer_ref,
                expires_at,options_json)
                VALUES (%s,'ci-clinic',%s,'ci-offer',
                        CLOCK_TIMESTAMP()+INTERVAL '5 minutes',
                        '[["slot-ci","2026-11-18T09:00:00-03:00"]]'::jsonb)""",
                (self.run_id, "a"*64))
            conn.execute("""INSERT INTO nexus_v6_test.outbound_attempts (
                run_id,clinic_id,sender_digest,offer_ref,
                message_ref,menu_kind,payload_digest,state)
                VALUES (%s,'ci-clinic',%s,'ci-offer',
                        'ci-menu-1','SLOT',%s,%s)""",
                (self.run_id, "a"*64, "b"*64, state))

    def test_unresolved_meta_attempt_cannot_close_run_or_hide_status(self):
        self.insert_run()
        self.insert_outbound_attempt()
        self.assertTrue(self.manager.expire_once(self.run_id))
        self.assertFalse(self.manager.close_empty_once(self.run_id))
        self.assertFalse(self.manager.close_resolved_once(self.run_id))
        status = self.manager.status(self.run_id)
        self.assertEqual(status["outbound_attempts"], 1)
        self.assertEqual(status["outbound_unresolved"], 1)
        self.assertEqual(status["unresolved_operations"], 0)
        result = self.manager.sweep_expired_once()
        self.assertEqual(result["held_used_or_leased"], 1)
        self.assertEqual(status["fence_state"], "HOLD")

    def test_no_premature_expiry(self):
        self.insert_run(expired=False)
        self.assertFalse(self.manager.expire_once(self.run_id))
        self.assertFalse(self.manager.close_empty_once(self.run_id))
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "RUNNING")

    def test_watchdog_closes_expired_empty_run(self):
        self.insert_run()
        result = self.manager.sweep_expired_once()
        self.assertEqual(result, {
            "scanned": 1, "held": 1, "closed_empty": 1,
            "closed_confirmed": 0, "held_used_or_leased": 0,
        })
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "CLOSED")
        self.assertEqual(self.manager.sweep_expired_once()["scanned"], 0)

    def test_watchdog_holds_used_run_and_never_retries(self):
        self.insert_run()
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.bookings
                (run_id,clinic_id,calendar_id,operation_ref,slot_id,state,
                 write_attempted_at)
                VALUES (%s,'ci-clinic','ci-calendar','ci-unknown','ci-slot',
                        'WRITE_ATTEMPTED',CLOCK_TIMESTAMP())""", (self.run_id,))
        result = self.manager.sweep_expired_once()
        self.assertEqual(result["held_used_or_leased"], 1)
        self.assertEqual(result["closed_empty"], 0)
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "HOLD")
        self.assertFalse(self.manager.close_empty_once(self.run_id))

    def test_active_lease_prevents_closure_until_explicit_release(self):
        self.insert_run()
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.leases (run_id,lease_ref,state)
                         VALUES (%s,'ci-lease-01','ACTIVE')""",
                         (self.run_id,))
        self.assertTrue(self.manager.expire_once(self.run_id))
        self.assertFalse(self.manager.close_empty_once(self.run_id))
        self.assertEqual(self.manager.sweep_expired_once()["closed_empty"], 0)
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.leases
                         SET state='RELEASED', released_at=CLOCK_TIMESTAMP()
                         WHERE run_id=%s AND lease_ref='ci-lease-01'""",
                         (self.run_id,))
        self.assertTrue(self.manager.close_empty_once(self.run_id))
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "CLOSED")

    def test_watchdog_ignores_unexpired_run(self):
        self.insert_run(expired=False)
        self.assertEqual(self.manager.sweep_expired_once()["scanned"], 0)
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "RUNNING")

    def test_watchdog_rejects_invalid_batch_size(self):
        from scripts.v6_pg_lifecycle import V6LifecycleRejected
        with self.assertRaises(V6LifecycleRejected):
            self.manager.sweep_expired_once(max_runs=0)


    def test_confirmed_booking_can_close_and_keeps_receipt(self):
        self.insert_run()
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.bookings
                (run_id,clinic_id,calendar_id,operation_ref,slot_id,state,event_id,
                 write_attempted_at)
                VALUES (%s,'ci-clinic','ci-calendar','op-confirmed','slot-confirmed',
                        'CONFIRMED','event-ci-confirmed',CLOCK_TIMESTAMP())""",
                (self.run_id,))
        self.assertTrue(self.manager.expire_once(self.run_id))
        self.assertTrue(self.manager.close_resolved_once(self.run_id))
        self.assertFalse(self.manager.close_resolved_once(self.run_id))
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "CLOSED")
        with self.connect() as conn:
            state, event_id = conn.execute("""SELECT state,event_id
                FROM nexus_v6_test.bookings WHERE run_id=%s""",
                (self.run_id,)).fetchone()
        self.assertEqual((state,event_id), ("CONFIRMED", "event-ci-confirmed"))

    def test_watchdog_closes_confirmed_and_preserves_booking(self):
        self.insert_run()
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.bookings
                (run_id,clinic_id,calendar_id,operation_ref,slot_id,state,event_id,
                 write_attempted_at)
                VALUES (%s,'ci-clinic','ci-calendar','op-confirmed','slot-confirmed',
                        'CONFIRMED','event-ci-confirmed',CLOCK_TIMESTAMP())""",
                (self.run_id,))
        result = self.manager.sweep_expired_once()
        self.assertEqual(result["closed_empty"], 0)
        self.assertEqual(result["closed_confirmed"], 1)
        self.assertEqual(result["held_used_or_leased"], 0)
        self.assertEqual(self.manager.status(self.run_id)["booking_count"], 1)
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "CLOSED")

    def test_confirmed_with_active_lease_must_not_close(self):
        self.insert_run()
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.bookings
                (run_id,clinic_id,calendar_id,operation_ref,slot_id,state,event_id,
                 write_attempted_at)
                VALUES (%s,'ci-clinic','ci-calendar','op-confirmed','slot-confirmed',
                        'CONFIRMED','event-ci-confirmed',CLOCK_TIMESTAMP())""",
                (self.run_id,))
            conn.execute("""INSERT INTO nexus_v6_test.leases
                (run_id,lease_ref,state) VALUES (%s,'lease-still-active','ACTIVE')""",
                (self.run_id,))
        self.assertTrue(self.manager.expire_once(self.run_id))
        self.assertFalse(self.manager.close_resolved_once(self.run_id))
        self.assertEqual(self.manager.sweep_expired_once()["closed_empty"], 0)
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "HOLD")

    def test_claimed_without_remote_receipt_cannot_close(self):
        self.insert_run()
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.bookings
                (run_id,clinic_id,calendar_id,operation_ref,slot_id,state)
                VALUES (%s,'ci-clinic','ci-calendar','op-unresolved','slot-unresolved',
                        'CLAIMED')""", (self.run_id,))
        self.assertTrue(self.manager.expire_once(self.run_id))
        self.assertFalse(self.manager.close_resolved_once(self.run_id))
        self.assertEqual(self.manager.sweep_expired_once()["closed_empty"], 0)
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "HOLD")
        self.assertEqual(self.manager.status(self.run_id)["unresolved_operations"], 1)


    def test_empty_calendar_event_id_cannot_close_or_hide_unresolved_receipt(self):
        """A forged CONFIRMED row without an event ID must remain on HOLD."""
        self.insert_run()
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.bookings
                (run_id,clinic_id,calendar_id,operation_ref,slot_id,state,event_id)
                VALUES (%s,'ci-clinic','ci-calendar','op-empty-event',
                        'slot-empty-event','CONFIRMED','')""", (self.run_id,))
        self.assertTrue(self.manager.expire_once(self.run_id))
        self.assertFalse(self.manager.close_resolved_once(self.run_id))
        self.assertEqual(self.manager.status(self.run_id)["unresolved_operations"], 1)
        result = self.manager.sweep_expired_once()
        self.assertEqual(result["closed_confirmed"], 0)
        self.assertEqual(result["held_used_or_leased"], 1)
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "HOLD")


if __name__ == "__main__":
    unittest.main()
