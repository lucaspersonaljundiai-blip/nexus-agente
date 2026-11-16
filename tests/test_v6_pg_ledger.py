import unittest
from datetime import datetime, timedelta, timezone
from scripts.v6_independent_booking import Request
from scripts.v6_pg_ledger import V6PgStore, V6StorageUnavailable


class FakeDatabase:
    def __init__(self):
        now = datetime(2026, 11, 15, 21, tzinfo=timezone.utc)
        self.run = ("clinic-1", "calendar-test-1", now - timedelta(minutes=1),
                    now + timedelta(minutes=10), now + timedelta(hours=1),
                    "RUNNING", True, True, True, now)
        self.bookings = {}
        self.connections = 0
        self.autocommit = False

    def __call__(self):
        self.connections += 1
        return FakeConnection(self)


class FakeConnection:
    def __init__(self, db):
        self.db, self.autocommit = db, db.autocommit
        self.closed = False
    def cursor(self): return FakeCursor(self.db)
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def close(self): self.closed = True


class FakeCursor:
    def __init__(self, db):
        self.db, self._result, self.rowcount = db, None, 0
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def close(self): pass
    def fetchone(self):
        value, self._result = self._result, None
        return value
    def execute(self, sql, params):
        self.rowcount, self._result = 0, None
        if "FROM nexus_v6_test.locked_run_state" in sql:
            self._result = self.db.run
        elif "INSERT INTO nexus_v6_test.bookings" in sql:
            run, clinic, calendar, operation, slot = params
            key = (run, operation)
            if key not in self.db.bookings and all(
                (v["clinic"], v["calendar"], v["slot"]) !=
                (clinic, calendar, slot) for v in self.db.bookings.values()
            ):
                self.db.bookings[key] = dict(clinic=clinic,calendar=calendar,
                     slot=slot,state="CLAIMED",attempt=None,event=None)
                self._result, self.rowcount = ("CLAIMED",), 1
        elif "SELECT slot_id,state,write_attempted_at" in sql:
            v = self.db.bookings.get(tuple(params))
            if v: self._result = (v["slot"], v["state"], v["attempt"])
        elif "SET state='WRITE_ATTEMPTED'" in sql:
            run, operation, slot = params
            v = self.db.bookings.get((run, operation))
            if v and v["slot"] == slot and v["state"] == "CLAIMED" and v["attempt"] is None:
                v["state"], v["attempt"] = "WRITE_ATTEMPTED", True
                self._result, self.rowcount = (operation,), 1
        elif "SELECT clinic_id,calendar_id,slot_id,state,event_id" in sql:
            v = self.db.bookings.get(tuple(params))
            if v: self._result = (v["clinic"],v["calendar"],v["slot"],v["state"],v["event"])
        elif "SET state='CONFIRMED'" in sql:
            event, run, operation = params
            v = self.db.bookings[(run, operation)]
            v["event"], v["state"] = event, "CONFIRMED"
            self.rowcount = 1
        else:
            raise AssertionError("Unexpected SQL: " + sql[:100])


class V6PgLedgerTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDatabase()
        self.req = Request("nia-v6-test-001", "clinic-1", "operation-1", "slot-1")
        self.store = V6PgStore(self.db, run_id=self.req.run_id,
                               clinic_id=self.req.clinic_id,
                               calendar_id="calendar-test-1")

    def test_single_attempt_and_idempotent_confirmation(self):
        self.assertTrue(self.store.authorize_under_lock(self.req))
        self.assertEqual(self.store.claim_once(self.req), "CLAIMED")
        self.assertEqual(self.store.claim_once(self.req), "CLAIMED")
        self.assertTrue(self.store.mark_write_attempt_once(self.req))
        self.assertFalse(self.store.mark_write_attempt_once(self.req))
        self.assertEqual(self.store.claim_once(self.req), "ALREADY_CLAIMED")
        self.assertTrue(self.store.confirm_once(self.req, "event-12345"))
        self.assertTrue(self.store.confirm_once(self.req, "event-12345"))
        self.assertFalse(self.store.confirm_once(self.req, "event-99999"))
        self.assertEqual(self.store.claim_once(self.req), "CONFIRMED")

    def test_same_slot_different_operation_is_conflict(self):
        self.assertEqual(self.store.claim_once(self.req), "CLAIMED")
        competing = Request(self.req.run_id, self.req.clinic_id, "operation-2", self.req.slot_id)
        self.assertEqual(self.store.claim_once(competing), "CONFLICT")
        self.assertEqual(len(self.db.bookings), 1)

    def test_revoked_or_expired_cannot_claim_or_attempt(self):
        run = list(self.db.run)
        run[6] = False  # relay off
        self.db.run = tuple(run)
        self.assertFalse(self.store.authorize_under_lock(self.req))
        self.assertEqual(self.store.claim_once(self.req), "DENIED")
        self.assertFalse(self.store.mark_write_attempt_once(self.req))
        run[6] = True
        run[9] = run[3]  # now at end of window
        self.db.run = tuple(run)
        self.assertFalse(self.store.authorize_under_lock(self.req))
        self.assertEqual(self.store.claim_once(self.req), "DENIED")

    def test_calendar_binding_mismatch_is_denied(self):
        run = list(self.db.run)
        run[1] = "unexpected-calendar"
        self.db.run = tuple(run)
        self.assertEqual(self.store.claim_once(self.req), "DENIED")

    def test_autocommit_connection_is_rejected(self):
        self.db.autocommit = True
        with self.assertRaises(V6StorageUnavailable):
            self.store.authorize_under_lock(self.req)

    def test_no_remote_credential_or_connection_on_construction(self):
        db = FakeDatabase()
        store = V6PgStore(db, run_id=self.req.run_id, clinic_id=self.req.clinic_id,
                          calendar_id="calendar-test-1")
        self.assertEqual(db.connections, 0)
        self.assertIsNotNone(store)


if __name__ == "__main__":
    unittest.main()
