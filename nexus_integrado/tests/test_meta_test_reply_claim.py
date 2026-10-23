"""One-shot Meta Postgres claim tests: in-memory mocks, no real connections."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from nexus_adaptacao import meta_test_reply_once as one
from test_meta_test_reply_once import fake_config, SENDER


class FakeCursor:
    def __init__(self, row=("hashed-inbound-key",), inserted=1):
        self.row = row
        self.inserted = inserted
        self.rowcount = 0
        self.operations = []
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def execute(self, sql, params=()):
        self.operations.append((sql, params))
        if "INSERT INTO" in sql:
            self.rowcount = self.inserted
    def fetchone(self):
        return self.row


class FakeDb:
    def __init__(self, cursor):
        self.cur = cursor
        self.committed = False
    def __enter__(self):
        return self
    def __exit__(self, typ, *args):
        self.committed = typ is None
        return False
    def cursor(self):
        return self.cur


class MetaDurableReplyTests(unittest.TestCase):
    def invoke(self, cursor):
        db = FakeDb(cursor)
        def operation():
            with patch.dict("sys.modules", {"psycopg": SimpleNamespace(
                    connect=lambda *_a, **_kw: db)}):
                return one._claim_one_receipt(
                    one.preflight(fake_config()), now=1792600000)
        return db, operation

    def test_valid_receipt_claimed_in_database_before_transport(self):
        cursor = FakeCursor()
        db, operation = self.invoke(cursor)
        self.assertEqual(operation(), "lab-single-reply-user-approved-2026-10-22")
        self.assertTrue(db.committed)
        self.assertEqual(len(cursor.operations), 3)
        self.assertIn("nexus_meta_sandbox_events", cursor.operations[1][0])
        self.assertIn("ON CONFLICT", cursor.operations[2][0])
        self.assertNotIn(SENDER, str(cursor.operations))

    def test_different_inbounds_use_the_same_single_approval_claim(self):
        claims = []
        for inbound in ("first-authenticated-inbound", "later-authenticated-inbound"):
            cursor = FakeCursor(row=(inbound,))
            db, operation = self.invoke(cursor)
            claimed = operation()
            self.assertTrue(db.committed)
            sql, params = cursor.operations[-1]
            self.assertIn("ON CONFLICT (clinic_id, inbound_event_key) DO NOTHING", sql)
            self.assertEqual(params[1], claimed)
            self.assertNotEqual(params[1], inbound)
            claims.append(params[:2])
        # Same database uniqueness key, regardless of the newest inbound.
        self.assertEqual(claims[0], claims[1])

    def test_later_inbound_cannot_bypass_an_existing_approval_claim(self):
        cursor = FakeCursor(row=("later-authenticated-inbound",), inserted=0)
        db, operation = self.invoke(cursor)
        with self.assertRaisesRegex(PermissionError, "Already attempted"):
            operation()
        self.assertFalse(db.committed)
        self.assertEqual(cursor.operations[-1][1][1],
                         "lab-single-reply-user-approved-2026-10-22")

    def test_existing_claim_prevents_duplicate(self):
        db, operation = self.invoke(FakeCursor(inserted=0))
        with self.assertRaises(PermissionError):
            operation()
        self.assertFalse(db.committed)

    def test_no_recent_inbound_receipt_prevents_any_insert(self):
        cursor = FakeCursor(row=None)
        db, operation = self.invoke(cursor)
        with self.assertRaises(PermissionError):
            operation()
        self.assertFalse(db.committed)
        self.assertEqual(len(cursor.operations), 2)


if __name__ == "__main__":
    unittest.main()

