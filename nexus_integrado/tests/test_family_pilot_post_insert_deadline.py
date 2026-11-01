"""Post-INSERT deadline contract; deterministic double, NOT a PG lock test.

The check is before confirmation, not a guarantee through outer COMMIT.
No provider, database, operational TTL or production configuration is used.
"""
from datetime import timedelta
import json
import unittest

from nexus_adaptacao import family_pilot_pg as p
from test_family_pilot_offer_snapshot import Cursor, KEY, NOW, TTL


class DeadlineCursor(Cursor):
    def __init__(self):
        super().__init__()
        self.after_insert_delay = 0
        self.window_lock_delay = 0
        self.post_insert_window_lock_delay = 0
        self.remove_window_after_insert = False
        self.window = (NOW - timedelta(seconds=10), NOW + timedelta(seconds=TTL * 2))
        self.inserted = False
        self.clock_failure = False
        self.savepoint = None
        self.outer_marker = "prior transaction work remains"

    def execute(self, sql, args=()):
        if sql == "SAVEPOINT nexus_family_slot_claim":
            self.calls.append((sql, args)); self.savepoint = set(self.bookings)
            return
        if sql == "ROLLBACK TO SAVEPOINT nexus_family_slot_claim":
            self.calls.append((sql, args)); self.bookings = set(self.savepoint)
            return
        if sql == "RELEASE SAVEPOINT nexus_family_slot_claim":
            self.calls.append((sql, args)); self.savepoint = None
            return
        if sql.startswith("SELECT opens_at,closes_at"):
            self.calls.append((sql, args))
            self.now += timedelta(seconds=(self.post_insert_window_lock_delay
                if self.inserted else self.window_lock_delay))
            self.result = [self.window] if self.window is not None else []
            self.rowcount = -1
            return
        if sql.startswith("SELECT CLOCK_TIMESTAMP") and self.inserted and self.clock_failure:
            self.calls.append((sql, args))
            raise RuntimeError("synthetic post-insert clock failure")
        super().execute(sql, args)
        if sql.startswith("INSERT INTO nexus_family_pilot_bookings") and self.rowcount == 1:
            self.inserted = True
            if self.remove_window_after_insert:
                self.window = None
            # Simulate predicate evaluated before a wait, then successful insert
            # after the blocking transaction rolls back. No real lock is used.
            self.now += timedelta(seconds=self.after_insert_delay)
        elif sql.startswith("SELECT CLOCK_TIMESTAMP"):
            self.rowcount = -1  # SELECT must not overwrite the captured INSERT verdict


class PostInsertDeadlineTests(unittest.TestCase):
    def prepare(self):
        cur = DeadlineCursor(); key = ("clinic", "contact")
        cur.sessions[key] = dict(stage="exams", motive="motive", visit_kind="first",
            exams=None, exam_kind=None, selected_slot=None, offer_snapshot=None)
        cur.bookings.add(("another-clinic", "preexisting"))
        p._patient_turn(cur, *key, "2", offer_ttl_seconds=TTL, digest_key=KEY)
        offer = json.loads(cur.sessions[key]["offer_snapshot"])
        slot = offer["options"][1][0]
        p._patient_turn(cur, *key, p._offer_code(offer, slot, "select", KEY),
            input_kind="list_reply", offer_ttl_seconds=TTL, digest_key=KEY)
        return cur, key, offer, slot

    def confirm(self, cur, key, offer, slot, *, enforce_window=True):
        plan = {}
        # Exercise the real pre-INSERT phase/window checks too. Adversity
        # intended for post-INSERT is armed separately in DeadlineCursor.
        reply = p._patient_turn(cur, *key, p._offer_code(offer, slot, "confirm", KEY),
            input_kind="button_reply", offer_ttl_seconds=TTL, digest_key=KEY,
            reply_plan=plan, enforce_window=enforce_window)
        return reply, plan

    def assert_rolled_back_only_claim(self, cur):
        self.assertTrue(cur.inserted)
        self.assertEqual(cur.bookings, {("another-clinic", "preexisting")})
        self.assertEqual(cur.outer_marker, "prior transaction work remains")
        self.assertIsNone(cur.savepoint)
        commands = [sql for sql, _ in cur.calls]
        self.assertIn("ROLLBACK TO SAVEPOINT nexus_family_slot_claim", commands)
        self.assertIn("RELEASE SAVEPOINT nexus_family_slot_claim", commands)
        self.assertNotIn("COMMIT", commands)
        self.assertNotIn("ROLLBACK", commands)

    def test_offer_expired_during_insert_wait_rolls_back_before_confirmation(self):
        cur, key, offer, slot = self.prepare()
        cur.after_insert_delay = TTL
        reply, plan = self.confirm(cur, key, offer, slot)
        self.assert_rolled_back_only_claim(cur)
        self.assertIn("venceu", reply)
        self.assertEqual(reply, plan["interactive"]["body"]["text"])
        self.assertNotIn("CONFIRMADA", reply)
        self.assertEqual(cur.sessions[key]["stage"], "slots")
        self.assertIsNone(cur.sessions[key]["selected_slot"])

    def test_window_expired_during_insert_wait_rolls_back_and_closes(self):
        cur, key, offer, slot = self.prepare()
        cur.window = (NOW - timedelta(seconds=10), NOW + timedelta(seconds=1))
        cur.after_insert_delay = 1
        reply, plan = self.confirm(cur, key, offer, slot)
        self.assert_rolled_back_only_claim(cur)
        self.assertIn("DESAFIO ENCERRADO", reply)
        self.assertFalse(plan)
        self.assertIsNone(cur.sessions[key]["offer_snapshot"])

    def test_clock_read_after_window_lock_checks_both_deadlines(self):
        cur, key, offer, slot = self.prepare()
        cur.post_insert_window_lock_delay = TTL
        reply, _ = self.confirm(cur, key, offer, slot)
        self.assert_rolled_back_only_claim(cur)
        self.assertIn("venceu", reply)
        commands = [sql for sql, _ in cur.calls]
        insert_index = next(i for i, sql in enumerate(commands)
                            if sql.startswith("INSERT INTO nexus_family_pilot_bookings"))
        window_index = next(i for i, sql in enumerate(commands)
                            if i > insert_index and sql.startswith("SELECT opens_at"))
        self.assertTrue(any(sql.startswith("SELECT opens_at")
                            for sql in commands[:insert_index]))
        self.assertTrue(commands[window_index + 1].startswith("SELECT CLOCK_TIMESTAMP"))

    def test_missing_window_post_insert_cannot_confirm(self):
        cur, key, offer, slot = self.prepare()
        cur.remove_window_after_insert = True
        reply, _ = self.confirm(cur, key, offer, slot)
        self.assert_rolled_back_only_claim(cur)
        self.assertIn("ainda nao marcou", reply)

    def test_pre_insert_adversity_never_claims_or_uses_savepoint(self):
        for scenario in ("missing", "closed", "offer_expired", "lock_wait"):
            with self.subTest(scenario=scenario):
                cur, key, offer, slot = self.prepare()
                if scenario == "missing":
                    cur.window = None
                elif scenario == "closed":
                    cur.window = (NOW - timedelta(seconds=10), NOW)
                elif scenario == "offer_expired":
                    cur.now += timedelta(seconds=TTL)
                else:
                    cur.window_lock_delay = TTL
                reply, _ = self.confirm(cur, key, offer, slot)
                commands = [sql for sql, _ in cur.calls]
                self.assertFalse(cur.inserted)
                self.assertFalse(any(sql.startswith("INSERT INTO nexus_family_pilot_bookings")
                                     for sql in commands))
                self.assertFalse(any("SAVEPOINT" in sql for sql in commands))
                self.assertEqual(cur.bookings, {("another-clinic", "preexisting")})
                self.assertNotIn("CONFIRMADA", reply)
                self.assertNotEqual(cur.sessions[key]["stage"], "booked")

    def test_timely_insert_preserved_despite_select_rowcount_and_replay(self):
        cur, key, offer, slot = self.prepare()
        reply, _ = self.confirm(cur, key, offer, slot)
        self.assertIn("CONFIRMADA", reply)
        self.assertIn((key[0], slot), cur.bookings)
        self.assertIsNone(cur.savepoint)
        self.confirm(cur, key, offer, slot)
        inserts = [sql for sql, _ in cur.calls if sql.startswith("INSERT INTO nexus_family_pilot_bookings")]
        self.assertEqual(len(inserts), 1)
        self.assertFalse(any(sql.startswith("ROLLBACK") for sql, _ in cur.calls))

    def test_synthetic_non_window_path_also_enforces_offer_after_wait(self):
        cur, key, offer, slot = self.prepare()
        cur.after_insert_delay = TTL
        reply, _ = self.confirm(cur, key, offer, slot, enforce_window=False)
        self.assert_rolled_back_only_claim(cur)
        self.assertIn("venceu", reply)

    def test_post_insert_clock_error_undoes_claim_and_propagates(self):
        cur, key, offer, slot = self.prepare()
        cur.clock_failure = True
        with self.assertRaisesRegex(RuntimeError, "post-insert clock"):
            self.confirm(cur, key, offer, slot)
        self.assert_rolled_back_only_claim(cur)
        self.assertEqual(cur.sessions[key]["stage"], "confirm")


if __name__ == "__main__": unittest.main()
