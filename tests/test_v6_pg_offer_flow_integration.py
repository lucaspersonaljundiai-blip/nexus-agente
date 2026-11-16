"""Disposable PostgreSQL tests for durable V6 WhatsApp two-click protocol.

Never run against Render or another persistent database. No Meta or Google I/O.
"""
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from scripts.v6_existing_whatsapp_choice_bridge import V6SelectedSlot
from scripts.v6_whatsapp_confirmation import V6SecondClick
from scripts.v6_pg_offer_store import V6PgOfferStore

try:
    import psycopg
except ImportError:
    psycopg = None


@unittest.skipUnless(psycopg and os.environ.get("V6_TEST_DATABASE_DSN"),
                     "Exact disposable PostgreSQL database required")
class V6PgOfferFlowTests(unittest.TestCase):
    def setUp(self):
        dsn = os.environ["V6_TEST_DATABASE_DSN"]
        params = psycopg.conninfo.conninfo_to_dict(dsn)
        expected = dict(host="localhost", port="5432", dbname="nexus_v6_ci",
                        user="nexus_v6_ci")
        if any(params.get(k) != v for k, v in expected.items()):
            self.fail("Only the disposable NEXUS V6 CI database is permitted")
        self.connect = lambda: psycopg.connect(
            dsn, autocommit=False, connect_timeout=5)
        self.connect_runtime = lambda: psycopg.connect(
            dsn, autocommit=False, connect_timeout=5,
            options="-c role=nexus_v6_runtime")
        self.run_id = "nia-v6-offer-ci01"
        self.clinic = "ci-clinic"
        self.sender = "a" * 64
        self.selection_digest = "b" * 64
        self.confirm_digest = "c" * 64
        self.offer_ref = "ci-offer-1"
        self.slot = "ci-slot-1"
        self.now = datetime.now(timezone.utc)
        # Offer-issuance checks compare against the live PostgreSQL clock.
        # Never pin CI option timestamps to a calendar day: once that day
        # passes the test fails for the wrong reason (expired slots).
        self.options = [
            [self.slot, (self.now + timedelta(hours=3)).replace(
                microsecond=0).isoformat()],
            ["ci-slot-2", (self.now + timedelta(hours=4)).replace(
                microsecond=0).isoformat()],
        ]
        with self.connect() as conn:
            conn.execute("""TRUNCATE nexus_v6_test.outbound_attempts, nexus_v6_test.offers, nexus_v6_test.leases,
                             nexus_v6_test.bookings, nexus_v6_test.runs""")
            conn.execute("""INSERT INTO nexus_v6_test.runs
                    (run_id, clinic_id, calendar_id, opens_at, closes_at,
                     authority_until, fence_state, relay_enabled,
                     consent_current, calendar_exclusive)
                    VALUES (%s,%s,%s,%s,%s,%s,'RUNNING',TRUE,TRUE,TRUE)""",
                         (self.run_id, self.clinic, "ci-calendar-test",
                          self.now-timedelta(minutes=1),
                          self.now+timedelta(minutes=30),
                          self.now+timedelta(hours=1)))
            conn.execute("""INSERT INTO nexus_v6_test.offers
                    (run_id,clinic_id,sender_digest,offer_ref,
                     expires_at,options_json)
                    VALUES (%s,%s,%s,%s,%s,%s::jsonb)""",
                         (self.run_id, self.clinic, self.sender,
                          self.offer_ref, self.now+timedelta(minutes=10),
                          json.dumps(self.options)))
        self.store = V6PgOfferStore(
            self.connect_runtime, run_id=self.run_id,
            clinic_id=self.clinic, sender_digest=self.sender)

    def selected(self, digest=None, slot=None):
        return V6SelectedSlot(
            self.run_id, self.clinic, self.sender,
            digest or self.selection_digest, self.offer_ref,
            slot or self.slot)

    def confirmed(self, digest=None, slot=None, first=None):
        return V6SecondClick(
            self.run_id, self.clinic, self.sender,
            self.offer_ref, slot or self.slot,
            first or self.selection_digest,
            digest or self.confirm_digest)

    def fresh_offer(self, *, offer_ref=None, expires=None, options=None):
        from scripts.v6_reused_menus import V6Offer
        return V6Offer(
            self.run_id, self.clinic, self.sender,
            offer_ref or self.offer_ref,
            expires or self.now + timedelta(minutes=8),
            options or tuple((slot, label) for slot, label in self.options))

    def clear_test_offer(self):
        # Disposable CI fixture ONLY; do not use on Render.
        with self.connect() as conn:
            conn.execute("DELETE FROM nexus_v6_test.offers WHERE run_id=%s",
                         (self.run_id,))

    def test_issue_requires_fresh_read_and_is_idempotent(self):
        self.clear_test_offer()
        offer = self.fresh_offer()
        key = b"ci-key-only-" + b"x" * 32
        self.assertEqual(self.store.issue_once(
            offer, digest_key=key,
            fresh_availability_approval=lambda item: item == offer), "ISSUED")
        self.assertEqual(self.store.issue_once(
            offer, digest_key=key,
            fresh_availability_approval=lambda item: item == offer), "OFFER_REPLAY")
        self.assertEqual(self.store.current(self.offer_ref).state, "OFFERED")
        with self.connect() as conn:
            count = conn.execute(
                "SELECT count(*) FROM nexus_v6_test.bookings").fetchone()[0]
        self.assertEqual(count, 0)

    def test_issue_denied_without_current_availability_approval(self):
        self.clear_test_offer()
        offer = self.fresh_offer()
        key = b"ci-key-only-" + b"x" * 32
        self.assertEqual(self.store.issue_once(
            offer, digest_key=key, fresh_availability_approval=lambda _: False),
            "DENIED")
        self.assertEqual(self.store.issue_once(
            offer, digest_key=key, fresh_availability_approval=None),
            "DENIED")
        self.assertIsNone(self.store.current(self.offer_ref))

    def test_issue_denied_if_lifetime_exceeds_ten_minutes(self):
        self.clear_test_offer()
        offer = self.fresh_offer(expires=self.now + timedelta(minutes=30))
        self.assertEqual(self.store.issue_once(
            offer, digest_key=b"ci-key-only-" + b"x" * 32,
            fresh_availability_approval=lambda _: True), "DENIED")

    def test_issue_racing_workers_does_not_duplicate_offer(self):
        self.clear_test_offer()
        offer = self.fresh_offer()
        def issue(_):
            return self.store.issue_once(
                offer, digest_key=b"ci-key-only-" + b"x" * 32,
                fresh_availability_approval=lambda _: True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(issue, range(4)))
        self.assertEqual(results.count("ISSUED"), 1, results)
        self.assertEqual(results.count("OFFER_REPLAY"), 3, results)
        with self.connect() as conn:
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM nexus_v6_test.offers").fetchone()[0], 1)
        conflicting = self.fresh_offer(offer_ref="another-offer-ci")
        self.assertEqual(self.store.issue_once(
            conflicting, digest_key=b"ci-key-only-" + b"x" * 32,
            fresh_availability_approval=lambda _: True), "CONFLICT")

    def test_oversized_run_must_not_send_offer_or_accept_clicks(self):
        # Run authority must not be stretched to 24h through a stale consent
        # window, even if the fence/relay were erroneously left enabled.
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs
                SET closes_at=CLOCK_TIMESTAMP()+INTERVAL '24 hours',
                    authority_until=CLOCK_TIMESTAMP()+INTERVAL '25 hours'
                WHERE run_id=%s""", (self.run_id,))
        self.assertIsNone(self.store.current(self.offer_ref))
        self.assertEqual(self.store.record_selection(self.selected()), "DENIED")
        self.clear_test_offer()
        self.assertEqual(self.store.issue_once(
            self.fresh_offer(), digest_key=b"ci-key-only-" + b"x" * 32,
            fresh_availability_approval=lambda _: True), "DENIED")

    def test_oversized_authority_does_not_accept_confirmation(self):
        self.assertEqual(self.store.record_selection(self.selected()), "SELECTED")
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs
                SET authority_until=CLOCK_TIMESTAMP()+INTERVAL '24 hours'
                WHERE run_id=%s""", (self.run_id,))
        self.assertEqual(self.store.record_confirmation(self.confirmed()),
                         "DENIED")
        self.assertIsNone(self.store.current(self.offer_ref))

    def test_offer_persisted_only_with_scoped_google_busy_and_rule_slot(self):
        from scripts.v6_scoped_offer_availability import V6ScopedOfferApproval
        from nexus_integrado.nexus_adaptacao.rules import Slot
        from nexus_integrado.nexus_adaptacao.google_readonly import (
            GoogleBusySnapshot)
        self.clear_test_offer()
        start = self.now + timedelta(hours=3)
        end = start + timedelta(minutes=30)
        offer = self.fresh_offer(options=((
            self.slot, start.isoformat()),))
        approved_slot = Slot(
            self.slot, "dentistry-ci", "doctor-ci", "unit-ci",
            start, end, source_version="test-rules-v1")
        busy = GoogleBusySnapshot(
            "ci-calendar-test", "doctor-ci", "unit-ci",
            self.now, end + timedelta(hours=1), self.now, (),
            "ci-busy-snapshot")
        active = [True]
        guard = V6ScopedOfferApproval(
            self.run_id, self.clinic, "ci-calendar-test",
            "doctor-ci", "unit-ci", (approved_slot,),
            busy, lambda: self.now, lambda offer, slot: active[0])
        key = b"ci-key-only-" + b"x" * 32
        self.assertEqual(self.store.issue_once(
            offer, digest_key=key,
            fresh_availability_approval=guard), "ISSUED")
        self.assertEqual(self.store.current(self.offer_ref).state, "OFFERED")
        active[0] = False
        self.assertEqual(self.store.issue_once(
            offer, digest_key=key,
            fresh_availability_approval=guard), "DENIED")
        with self.connect() as conn:
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM nexus_v6_test.offers").fetchone()[0], 1)

    def test_two_distinct_durable_clicks_and_exact_replays(self):
        offer = self.store.current(self.offer_ref)
        self.assertEqual(offer.state, "OFFERED")
        self.assertEqual(offer.offer.options[0][0], self.slot)
        self.assertEqual(self.store.record_confirmation(self.confirmed()), "DENIED")
        self.assertEqual(self.store.record_selection(self.selected()), "SELECTED")
        after_first = self.store.current(self.offer_ref)
        self.assertEqual(after_first.state, "SELECTED")
        self.assertEqual(after_first.selection_event_digest, self.selection_digest)
        self.assertEqual(self.store.record_selection(self.selected()),
                         "SELECTION_REPLAY")
        self.assertEqual(self.store.record_selection(
            self.selected(digest="d" * 64)), "DENIED")
        self.assertEqual(self.store.record_confirmation(self.confirmed()),
                         "CONFIRMED_CLICK")
        self.assertEqual(self.store.record_confirmation(self.confirmed()),
                         "CONFIRMATION_REPLAY")
        self.assertEqual(self.store.record_confirmation(
            self.confirmed(digest="e" * 64)), "DENIED")
        self.assertEqual(self.store.record_selection(self.selected()), "SELECTION_REPLAY")
        with self.connect() as conn:
            row = conn.execute("""SELECT state,selected_slot,
                selection_event_digest,confirmation_event_digest
                FROM nexus_v6_test.offers WHERE run_id=%s""",
                               (self.run_id,)).fetchone()
            bookings = conn.execute(
                "SELECT count(*) FROM nexus_v6_test.bookings").fetchone()[0]
        self.assertEqual(row, ("CONFIRMED", self.slot,
                               self.selection_digest, self.confirm_digest))
        self.assertEqual(bookings, 0, "Two clicks alone must not book Calendar")

    def test_same_meta_event_cannot_confirm_both_steps(self):
        self.assertEqual(self.store.record_selection(self.selected()), "SELECTED")
        self.assertEqual(self.store.record_confirmation(
            self.confirmed(digest=self.selection_digest)), "DENIED")
        self.assertEqual(self.store.current(self.offer_ref).state, "SELECTED")

    def test_wrong_slot_or_first_message_cannot_confirm(self):
        self.assertEqual(self.store.record_selection(self.selected()), "SELECTED")
        self.assertEqual(self.store.record_confirmation(
            self.confirmed(slot="ci-slot-2")), "DENIED")
        self.assertEqual(self.store.record_confirmation(
            self.confirmed(first="f" * 64)), "DENIED")

    def test_expiration_and_revocation_fail_closed(self):
        self.assertEqual(self.store.record_selection(self.selected()), "SELECTED")
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.offers
                SET expires_at=CLOCK_TIMESTAMP()-INTERVAL '1 second'
                WHERE run_id=%s""", (self.run_id,))
        self.assertIsNone(self.store.current(self.offer_ref))
        self.assertEqual(self.store.record_confirmation(self.confirmed()), "DENIED")
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.offers
                SET expires_at=CLOCK_TIMESTAMP()+INTERVAL '5 minutes'
                WHERE run_id=%s""", (self.run_id,))
            conn.execute("""UPDATE nexus_v6_test.runs
                SET relay_enabled=FALSE WHERE run_id=%s""", (self.run_id,))
        self.assertIsNone(self.store.current(self.offer_ref))
        self.assertEqual(self.store.record_confirmation(self.confirmed()), "DENIED")

    def test_concurrent_confirmations_only_one_transition(self):
        self.assertEqual(self.store.record_selection(self.selected()), "SELECTED")
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(self.store.record_confirmation,
                                    [self.confirmed()] * 4))
        self.assertEqual(results.count("CONFIRMED_CLICK"), 1, results)
        self.assertEqual(results.count("CONFIRMATION_REPLAY"), 3, results)


if __name__ == "__main__":
    unittest.main()
