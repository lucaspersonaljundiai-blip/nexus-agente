"""Offline #99 regressions. SQL double, NOT PostgreSQL/concurrency/E2E proof.

UX proposal only: hidden generation-bound interactive IDs; main team/Trinity
approval is required before activation. Never call real DB or transports here.
"""
import copy
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch

from nexus_adaptacao import family_pilot_pg as p
from nexus_adaptacao.family_pilot_buttons import build_reply_payload

NOW = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
KEY = b"fixture-only-key-never-real-secret-123456"
TTL = 120  # test input, not an approved operational default
SLOTS = (("A", "Monday 09 UTC"), ("B", "Monday 10 UTC"), ("C", "Monday 11 UTC"))


class Cursor:
    """Minimal SQL contract double; no claims about real lock semantics."""
    def __init__(self):
        self.now = NOW
        self.sessions = {}
        self.bookings = set()
        self.rowcount = 0
        self.result = []
        self.calls = []
        self.conflict = False
        self.expire_during_insert = False
        self.savepoints = {}
        self.window = (NOW - timedelta(days=1), NOW + timedelta(days=1))

    def execute(self, sql, args=()):
        self.calls.append((sql, args))
        if sql.startswith("SAVEPOINT "):
            self.savepoints[sql.split()[-1]] = (copy.deepcopy(self.sessions), set(self.bookings))
            self.rowcount = -1
        elif sql.startswith("ROLLBACK TO SAVEPOINT "):
            sessions, bookings = self.savepoints[sql.split()[-1]]
            self.sessions, self.bookings = copy.deepcopy(sessions), set(bookings)
            self.rowcount = -1
        elif sql.startswith("RELEASE SAVEPOINT "):
            del self.savepoints[sql.split()[-1]]
            self.rowcount = -1
        elif sql.startswith("SELECT opens_at,closes_at"):
            self.result = [self.window] if self.window is not None else []
        elif sql.startswith("SELECT CLOCK_TIMESTAMP"):
            self.result = [(self.now,)]
        elif sql.startswith("SELECT slot_id"):
            self.result = [(slot,) for clinic, slot in self.bookings if clinic == args[0]]
        elif sql.startswith("INSERT INTO nexus_family_pilot_sessions"):
            self.sessions.setdefault(args, dict(stage="idle", motive=None,
                visit_kind=None, exams=None, exam_kind=None, selected_slot=None, offer_snapshot=None))
        elif sql.startswith("SELECT stage,"):
            self.result = [tuple(self.sessions[args][k] for k in p._SESSION_FIELDS)]
        elif sql.startswith("UPDATE nexus_family_pilot_sessions"):
            self.sessions[args[-2:]] = dict(zip(p._SESSION_FIELDS, args[:-2]))
        elif sql.startswith("INSERT INTO nexus_family_pilot_bookings"):
            if self.expire_during_insert:
                self.now += timedelta(seconds=TTL)
            self.rowcount = int(not self.conflict and (args[0], args[1]) not in self.bookings
                                and self.now < datetime.fromisoformat(args[-1]))
            if self.rowcount:
                self.bookings.add((args[0], args[1]))
        else:
            raise AssertionError("Unexpected SQL: " + sql)

    def fetchone(self):
        return self.result[0] if self.result else None

    def fetchall(self):
        return self.result


class OfferTests(unittest.TestCase):
    def setUp(self):
        self.cur = Cursor()
        self.slots = patch.object(p, "SLOTS", SLOTS)
        self.slots.start()
        self.addCleanup(self.slots.stop)
        self.key = ("clinic", "contact")
        self.cur.sessions[self.key] = dict(stage="exams", motive="motive", visit_kind="first",
            exams=None, exam_kind=None, selected_slot=None, offer_snapshot=None)
        self.menu = self.turn("2")
        self.original = copy.deepcopy(self.session)
        self.offer = json.loads(self.session["offer_snapshot"])
        self.code = p._offer_code(self.offer, "B", "select", KEY)
        self.confirm = p._offer_code(self.offer, "B", "confirm", KEY)
        self.back = p._offer_code(self.offer, "B", "back", KEY)

    @property
    def session(self):
        return self.cur.sessions[self.key]

    def turn(self, text, **kw):
        self.plan = {}
        return p._patient_turn(self.cur, *self.key, text, offer_ttl_seconds=TTL,
            digest_key=KEY, reply_plan=self.plan, **kw)

    def inserts(self):
        return [(sql, args) for sql, args in self.cur.calls
                if sql.startswith("INSERT INTO nexus_family_pilot_bookings")]

    def test_menu_saved_exact_order_and_bound_identity(self):
        self.assertEqual(self.offer["options"], [list(x) for x in SLOTS])
        self.assertEqual((self.offer["clinic"], self.offer["contact"]), self.key)
        self.assertNotIn(self.code, self.menu)
        self.assertIn(self.code, json.dumps(self.plan))
        self.assertEqual(self.session["stage"], "slots")
        self.assertIn("FOR UPDATE", next(sql for sql, _ in self.cur.calls if sql.startswith("SELECT stage,")))

    def test_remove_a_still_selects_b_and_keeps_snapshot(self):
        self.cur.bookings.add(("clinic", "A"))
        self.turn(self.code, input_kind="list_reply")
        self.assertEqual(self.session["selected_slot"], "B")
        self.assertEqual(self.session["offer_snapshot"], self.original["offer_snapshot"])
        self.assertFalse(self.inserts())

    def test_remove_b_never_selects_c_and_regenerates(self):
        self.cur.bookings.add(("clinic", "B"))
        self.assertIn("indisponivel", self.turn(self.code, input_kind="list_reply"))
        self.assertIsNone(self.session["selected_slot"])
        self.assertNotEqual(json.loads(self.session["offer_snapshot"])["id"], self.offer["id"])
        self.assertEqual(self.session["stage"], "slots")
        self.assertFalse(self.inserts())

    def test_reordering_does_not_change_index_meaning(self):
        with patch.object(p, "SLOTS", tuple(reversed(SLOTS))):
            self.turn(self.code, input_kind="list_reply")
        self.assertEqual(self.session["selected_slot"], "B")

    def test_changed_slot_label_timezone_requires_new_choice(self):
        with patch.object(p, "SLOTS", (SLOTS[0], ("B", "Tuesday 10 BRT"), SLOTS[2])):
            self.assertIn("mudou", self.turn(self.code, input_kind="list_reply"))
        self.assertIsNone(self.session["selected_slot"])
        self.assertFalse(self.inserts())

    def test_bare_number_rejected_without_replacing_offer(self):
        self.turn("2")
        self.assertEqual(self.session, self.original)
        self.assertFalse(self.inserts())

    def test_expiry_and_missing_corrupt_legacy_offer_fail_closed(self):
        for raw in (None, "broken", "[]", '{"v":true}', self.original["offer_snapshot"]):
            with self.subTest(raw=raw):
                self.cur.sessions[self.key] = copy.deepcopy(self.original)
                self.session["offer_snapshot"] = raw
                self.cur.now = NOW + timedelta(seconds=TTL)
                self.turn(self.code, input_kind="list_reply")
                self.assertIsNone(self.session["selected_slot"])
                self.assertFalse(self.inserts())

    def test_foreign_tenant_and_contact_snapshots_rejected(self):
        for field in ("clinic", "contact"):
            with self.subTest(field=field):
                self.cur.sessions[self.key] = copy.deepcopy(self.original)
                other = dict(self.offer, **{field: "other"})
                self.session["offer_snapshot"] = json.dumps(other)
                self.turn(self.code, input_kind="list_reply")
                self.assertIsNone(self.session["selected_slot"])
                self.assertFalse(self.inserts())

    def test_old_generation_cannot_select_new_offer(self):
        self.turn(self.code, input_kind="list_reply")
        self.turn(self.back, input_kind="button_reply")
        new = copy.deepcopy(self.session)
        self.turn(self.code, input_kind="list_reply")
        self.assertIsNone(self.session["selected_slot"])
        self.assertNotEqual(self.session["offer_snapshot"], self.original["offer_snapshot"])
        self.assertFalse(self.inserts())

    def test_old_confirmation_and_static_button_cannot_confirm_new_selection(self):
        self.turn(self.code, input_kind="list_reply")
        self.turn(self.back, input_kind="button_reply")
        new = json.loads(self.session["offer_snapshot"])
        self.turn(p._offer_code(new, "A", "select", KEY), input_kind="list_reply")
        for text in ("NX_CONF_CONFIRMAR", "CONFIRMAR", "CONFIRMAR " + self.code):
            self.turn(text)
        self.assertEqual(self.session["stage"], "confirm")
        self.assertFalse(self.inserts())

    def test_confirmation_wrong_option_same_generation_rejected(self):
        self.turn(self.code, input_kind="list_reply")
        self.turn(p._offer_code(self.offer, "A", "confirm", KEY), input_kind="button_reply")
        self.assertFalse(self.inserts())

    def test_successful_confirmation_replay_no_second_insert(self):
        self.turn(self.code, input_kind="list_reply")
        self.turn(self.code, input_kind="list_reply")  # repeated selection cannot confirm
        self.assertFalse(self.inserts())
        self.turn(self.confirm, input_kind="button_reply")
        self.turn(self.confirm, input_kind="button_reply")
        self.assertEqual(self.session["stage"], "booked")
        self.assertEqual(len(self.inserts()), 1)
        sql, args = self.inserts()[0]
        self.assertIn("ON CONFLICT DO NOTHING", sql)
        self.assertIn("CLOCK_TIMESTAMP() < %s::timestamptz", sql)
        self.assertEqual(args[1], "B")
        self.assertEqual(self.cur.bookings, {("clinic", "B")})

    def test_production_path_retains_consent_role_window_and_expiry_predicates(self):
        self.turn(self.code, input_kind="list_reply")
        with patch("nexus_adaptacao.family_pilot_window.phase", return_value="open"):
            self.turn(self.confirm, input_kind="button_reply", enforce_window=True)
        sql, _ = self.inserts()[0]
        for clause in ("c.consent_confirmed=TRUE", "c.role IN", "w.closes_at", "w.opens_at",
                       "CLOCK_TIMESTAMP() < %s::timestamptz", "ON CONFLICT DO NOTHING"):
            self.assertIn(clause, sql)

    def test_expired_at_confirmation_does_not_insert(self):
        self.turn(self.code, input_kind="list_reply")
        self.cur.now += timedelta(seconds=TTL)
        self.turn(self.confirm, input_kind="button_reply")
        self.assertFalse(self.inserts())
        self.assertEqual(self.session["stage"], "slots")

    def test_changed_or_booked_after_selection_requires_new_choice(self):
        self.turn(self.code, input_kind="list_reply")
        self.cur.bookings.add(("clinic", "B"))
        self.turn(self.confirm, input_kind="button_reply")
        self.assertFalse(self.inserts())
        self.assertEqual(self.session["stage"], "slots")

    def test_atomic_insert_conflict_never_falls_back_to_c(self):
        self.turn(self.code, input_kind="list_reply")
        self.cur.conflict = True
        self.turn(self.confirm, input_kind="button_reply")
        self.assertEqual(len(self.inserts()), 1)
        self.assertEqual(self.inserts()[0][1][1], "B")
        self.assertFalse(self.cur.bookings)
        self.assertEqual(self.session["stage"], "slots")

    def test_expiry_during_insert_fails_closed_sql_contract_double(self):
        self.turn(self.code, input_kind="list_reply")
        self.cur.expire_during_insert = True
        self.turn(self.confirm, input_kind="button_reply")
        self.assertFalse(self.cur.bookings)
        self.assertEqual(self.session["stage"], "slots")

    def test_restart_stop_clear_offer(self):
        for text in ("REINICIAR", "PARAR"):
            self.cur.sessions[self.key] = copy.deepcopy(self.original)
            self.turn(text)
            self.assertIsNone(self.session["offer_snapshot"])
            self.assertIsNone(self.session["selected_slot"])

    def test_invalid_answer_does_not_overwrite_saved_snapshot(self):
        self.turn("not-a-code")
        self.assertEqual(self.session, self.original)

    def test_confirmation_payload_cannot_get_unbound_buttons(self):
        reply = self.turn(self.code, input_kind="list_reply")
        self.assertNotIn(self.code, reply)
        self.assertEqual(self.plan["interactive"]["type"], "button")
        self.assertEqual([b["reply"]["title"] for b in self.plan["interactive"]["action"]["buttons"]], ["Confirmar", "Voltar"])

    def test_no_runtime_schema_upgrade_or_constraint_removal(self):
        self.assertIn("PRIMARY KEY(clinic_id, slot_id)", p._BOOKING_SQL)
        self.assertIn("UNIQUE(clinic_id, contact_digest)", p._BOOKING_SQL)
        self.assertIn("offer_snapshot TEXT", p._SESSION_SQL)
        self.assertFalse(any("ALTER TABLE" in sql or "CREATE TABLE" in sql for sql, _ in self.cur.calls))


if __name__ == "__main__":
    unittest.main()
