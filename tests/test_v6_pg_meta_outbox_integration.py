"""PostgreSQL-backed V6 Meta outbox integration on disposable CI DB ONLY.

No Meta HTTP, no real user numbers, no persistent Render databases.
"""
import os
import json
import unittest
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor

from scripts.v6_pg_meta_outbox import V6PgMetaOutbox

try:
    import psycopg
except ImportError:
    psycopg = None


@unittest.skipUnless(psycopg and os.environ.get("V6_TEST_DATABASE_DSN"),
                     "Exact disposable CI PostgreSQL required")
class V6PgMetaOutboxIntegration(unittest.TestCase):
    def setUp(self):
        dsn = os.environ["V6_TEST_DATABASE_DSN"]
        params = psycopg.conninfo.conninfo_to_dict(dsn)
        expected = dict(host="localhost", port="5432",
                        dbname="nexus_v6_ci", user="nexus_v6_ci")
        if any(params.get(k) != v for k, v in expected.items()):
            self.fail("No Render/customer DB can run these tests")
        self.connect = lambda: psycopg.connect(
            dsn, autocommit=False, connect_timeout=5)
        self.runtime = lambda: psycopg.connect(
            dsn, autocommit=False, connect_timeout=5,
            options="-c role=nexus_v6_runtime")
        self.run = "nia-v6-meta-outbox-ci"
        self.clinic = "ci-clinic"
        self.sender = "a" * 64
        self.offer_ref = "offer-ci"
        self.at = datetime.now(timezone.utc)
        self.authorized = [True]
        with self.connect() as conn:
            conn.execute("""TRUNCATE nexus_v6_test.outbound_attempts,
                nexus_v6_test.offers, nexus_v6_test.leases,
                nexus_v6_test.bookings, nexus_v6_test.runs""")
            conn.execute("""INSERT INTO nexus_v6_test.runs (
               run_id,clinic_id,calendar_id,opens_at,closes_at,
               authority_until,fence_state,relay_enabled,consent_current,
               calendar_exclusive)
               VALUES (%s,%s,'ci-calendar-test',%s,%s,%s,
                       'RUNNING',TRUE,TRUE,TRUE)""",
                (self.run, self.clinic, self.at-timedelta(minutes=1),
                 self.at+timedelta(minutes=25),
                 self.at+timedelta(hours=1)))
            conn.execute("""INSERT INTO nexus_v6_test.offers (
                run_id,clinic_id,sender_digest,offer_ref,expires_at,options_json)
                VALUES (%s,%s,%s,%s,%s,%s::jsonb)""",
                (self.run, self.clinic, self.sender, self.offer_ref,
                 self.at+timedelta(minutes=9),
                 json.dumps([["slot-ci",
                              (self.at+timedelta(hours=3)).replace(
                                  microsecond=0).isoformat()]])))
        self.outbox = V6PgMetaOutbox(
            self.runtime, run_id=self.run, clinic_id=self.clinic,
            sender_digest=self.sender, digest_key=b"ci-digest-" + b"x" * 32,
            private_send_authority=lambda binding, offer, kind: (
                self.authorized[0] and binding == (
                    self.run, self.clinic, self.sender)
                and offer == self.offer_ref
                and kind in ("SLOT", "CONFIRM")), enabled=True)

    def claim(self, *, ref="ci-menu-1", kind="SLOT",
              payload="b" * 64):
        return self.outbox.claim_once(
            offer_ref=self.offer_ref, message_ref=ref,
            menu_kind=kind, payload_digest=payload)

    def row(self):
        with self.connect() as conn:
            return conn.execute("""SELECT message_ref,menu_kind,state,
                         provider_digest FROM
                         nexus_v6_test.outbound_attempts
                         WHERE run_id=%s ORDER BY message_ref""",
                (self.run,)).fetchall()

    def test_one_outbound_claim_even_after_retry_and_different_id(self):
        self.assertEqual(self.claim(), "CLAIMED")
        self.assertEqual(self.claim(), "ALREADY_ATTEMPTED")
        self.assertEqual(self.claim(ref="ci-menu-2"), "CONFLICT")
        self.assertEqual(self.claim(payload="f"*64), "CONFLICT")
        self.assertEqual(len(self.row()), 1)
        self.assertEqual(self.outbox.state(message_ref="ci-menu-1"),
                         "ATTEMPTED")

    def test_concurrent_workers_one_claim_per_offer_stage(self):
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(lambda _: self.claim(), range(5)))
        self.assertEqual(results.count("CLAIMED"), 1, results)
        self.assertEqual(results.count("ALREADY_ATTEMPTED"), 4, results)
        self.assertEqual(len(self.row()), 1)

    def test_unknown_result_has_no_retry_permission(self):
        self.assertEqual(self.claim(), "CLAIMED")
        self.assertEqual(self.outbox.complete_once(
            message_ref="ci-menu-1", outcome="UNKNOWN"), "RECORDED")
        self.assertEqual(self.claim(), "ALREADY_ATTEMPTED")
        self.assertEqual(self.outbox.complete_once(
            message_ref="ci-menu-1", outcome="UNKNOWN"), "ALREADY_RECORDED")
        self.assertEqual(self.row()[0][2], "UNKNOWN")

    def test_acceptance_stores_only_hash_and_no_raw_provider_id(self):
        self.assertEqual(self.claim(), "CLAIMED")
        self.assertEqual(self.outbox.complete_once(
            message_ref="ci-menu-1", outcome="ACCEPTED",
            provider_message_id="wamid.TEST.ci-1"), "RECORDED")
        self.assertEqual(self.outbox.complete_once(
            message_ref="ci-menu-1", outcome="ACCEPTED",
            provider_message_id="wamid.TEST.ci-1"), "ALREADY_RECORDED")
        self.assertEqual(self.outbox.complete_once(
            message_ref="ci-menu-1", outcome="ACCEPTED",
            provider_message_id="wamid.TEST.different"), "DENIED")
        self.assertEqual(self.row()[0][2], "ACCEPTED")
        digest = self.row()[0][3]
        self.assertEqual(len(digest), 64)
        self.assertNotIn("wamid.", digest)
        self.assertEqual(self.claim(ref="different-id"), "CONFLICT")

    def test_confirmation_requires_durable_selected_first_click(self):
        self.assertEqual(self.claim(ref="ci-confirm",kind="CONFIRM"), "DENIED")
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.offers
                SET state='SELECTED',selected_slot='slot-ci',
                    selection_event_digest=%s
                WHERE run_id=%s""", ("b"*64, self.run))
        self.assertEqual(self.claim(ref="ci-confirm",kind="CONFIRM"), "CLAIMED")
        self.assertEqual(self.claim(ref="ci-first",kind="SLOT"), "DENIED")
        self.assertEqual(self.row()[0][1], "CONFIRM")

    def test_revoke_or_expire_blocks_new_send(self):
        self.authorized[0] = False
        self.assertEqual(self.claim(), "DENIED")
        self.authorized[0] = True
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs
                SET relay_enabled=FALSE, fence_state='HOLD'
                WHERE run_id=%s""", (self.run,))
        self.assertEqual(self.claim(), "DENIED")

    def test_disabled_or_invalid_binding_never_creates_attempt(self):
        self.outbox._enabled = False
        self.assertEqual(self.claim(), "DENIED")
        self.outbox._enabled = True
        self.assertEqual(self.claim(payload="not-a-digest"), "DENIED")
        self.assertEqual(self.claim(ref="invalid space"), "DENIED")
        self.assertEqual(len(self.row()), 0)

    def test_runtime_cannot_delete_outbox_or_change_run(self):
        with self.runtime() as conn:
            allowed = conn.execute("""SELECT
                has_table_privilege(current_user,
                    'nexus_v6_test.outbound_attempts','DELETE'),
                has_table_privilege(current_user,
                    'nexus_v6_test.outbound_attempts','TRUNCATE'),
                has_table_privilege(current_user,
                    'nexus_v6_test.outbound_attempts','INSERT'),
                has_table_privilege(current_user,
                    'nexus_v6_test.runs','UPDATE')""").fetchone()
        self.assertEqual(allowed, (False, False, True, False))


if __name__ == "__main__":
    unittest.main()
