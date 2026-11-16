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

    def make_sender(self, *, deliver=True):
        from scripts.v6_private_meta_menu_sender import V6PrivateMenuSender
        from scripts.v6_meta_test_transport import V6MetaTestTransport
        from scripts.v6_pg_offer_store import V6PgOfferStore
        V6_CI_PHONE_ID = "123456789012345"
        self.http_calls = []

        class Accepted:
            def __init__(self, index):
                self.status = 200
                self.index = index
            def __enter__(self):
                return self
            def __exit__(self, *_):
                return False
            def read(self, n):
                return json.dumps({
                    "messages": [{"id": "wamid.TEST." + str(self.index)}]
                }).encode("utf-8")

        def opener(request, *, timeout):
            self.http_calls.append(request)
            if not deliver:
                raise OSError("simulated Meta outage")
            self.assertEqual(request.get_method(), "POST")
            self.assertTrue(request.full_url.startswith(
                "https://graph.facebook.com/v22.0/"+V6_CI_PHONE_ID+"/messages"))
            payload = json.loads(request.data)
            self.assertEqual(payload["to"], "5511999999999")
            self.assertEqual(payload["interactive"]["type"], "button")
            self.assertNotIn("attendees", payload)
            return Accepted(len(self.http_calls))

        meta = V6MetaTestTransport(
            access_token="fabricated-meta-token-"+"k"*50,
            graph_version="v22.0",
            test_phone_number_id=V6_CI_PHONE_ID,
            allowed_recipient="5511999999999",
            opener=opener, enabled=True)
        offers = V6PgOfferStore(
            self.runtime, run_id=self.run, clinic_id=self.clinic,
            sender_digest=self.sender)
        return V6PrivateMenuSender(
            offers=offers, outbox=self.outbox,
            meta=meta, digest_key=b"ci-digest-"+b"x"*32,
            allowed_recipient="5511999999999",
            clock=lambda: datetime.now(timezone.utc),
            operator_authority=lambda binding, snapshot, kind:
                self.authorized[0] and binding == (
                    self.run, self.clinic, self.sender),
            enabled=True)

    def test_first_and_second_real_meta_payloads_have_one_attempt_each(self):
        sender = self.make_sender()
        self.assertEqual(sender.send_slots_once(self.offer_ref),
                         "ACCEPTED_BY_META")
        self.assertEqual(sender.send_slots_once(self.offer_ref),
                         "ALREADY_ATTEMPTED")
        self.assertEqual(len(self.http_calls), 1)
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.offers
                SET state='SELECTED',selected_slot='slot-ci',
                    selection_event_digest=%s
                WHERE run_id=%s""", ("b"*64, self.run))
        self.assertEqual(sender.send_confirmation_once(self.offer_ref),
                         "ACCEPTED_BY_META")
        self.assertEqual(sender.send_confirmation_once(self.offer_ref),
                         "ALREADY_ATTEMPTED")
        self.assertEqual(len(self.http_calls), 2)
        self.assertEqual(sorted(r[1] for r in self.row()),
                         ["CONFIRM", "SLOT"])
        self.assertTrue(all(row[2]=="ACCEPTED" for row in self.row()))
        self.assertTrue(all(len(row[3])==64 for row in self.row()))

    def test_post_claim_revocation_prevents_network_and_does_not_retry(self):
        sender = self.make_sender()
        self.outbox.send_under_fence_once = lambda **_: None
        self.assertEqual(sender.send_slots_once(self.offer_ref),
                         "DENIED_NO_RETRY")
        self.assertEqual(len(self.http_calls), 0)
        self.assertEqual(sender.send_slots_once(self.offer_ref),
                         "ALREADY_ATTEMPTED")
        self.assertEqual(self.row()[0][2], "REJECTED")

    def test_operator_revoked_after_claim_never_sends(self):
        sender = self.make_sender()
        original_claim = self.outbox.claim_once
        def revoke_right_after_claim(**kwargs):
            result = original_claim(**kwargs)
            self.authorized[0] = False
            return result
        self.outbox.claim_once = revoke_right_after_claim
        self.assertEqual(sender.send_slots_once(self.offer_ref),
                         "DENIED_NO_RETRY")
        self.assertEqual(len(self.http_calls), 0)
        self.assertEqual(self.row()[0][2], "REJECTED")

    def test_meta_post_holds_run_lock_until_http_result(self):
        # A genuine concurrent DB HOLD must not commit in the vulnerable
        # gap between the permission check and the Meta POST. This test uses
        # the disposable PostgreSQL fixture and a fake Meta HTTP response.
        sender = self.make_sender()
        attempts = []
        class Receipt:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, n):
                return b'{"messages":[{"id":"wamid.TEST.fenced-meta"}]}'
        def fake_meta_http(request, *, timeout):
            with self.connect() as other:
                other.execute("SET LOCAL lock_timeout = '200ms'")
                with self.assertRaises(psycopg.errors.LockNotAvailable):
                    other.execute("""UPDATE nexus_v6_test.runs
                        SET fence_state='HOLD', relay_enabled=FALSE
                        WHERE run_id=%s""", (self.run,))
                attempts.append("STOP_BLOCKED_DURING_POST")
            return Receipt()
        sender._meta._opener = fake_meta_http
        self.assertEqual(sender.send_slots_once(self.offer_ref),
                         "ACCEPTED_BY_META")
        self.assertEqual(attempts, ["STOP_BLOCKED_DURING_POST"])
        # The lock is released after the POST; STOP can now commit.
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs
                SET fence_state='HOLD', relay_enabled=FALSE
                WHERE run_id=%s""", (self.run,))
        self.assertEqual(sender.send_slots_once(self.offer_ref),
                         "DENIED")
        self.assertEqual(len(self.row()), 1)

    def test_meta_timeout_cannot_trigger_retry(self):
        sender = self.make_sender(deliver=False)
        self.assertEqual(sender.send_slots_once(self.offer_ref),
                         "UNKNOWN_NO_RETRY")
        self.assertEqual(sender.send_slots_once(self.offer_ref),
                         "ALREADY_ATTEMPTED")
        self.assertEqual(len(self.http_calls), 1)
        self.assertEqual(self.row()[0][2], "UNKNOWN")

    def test_meta_provider_accepted_but_local_receipt_commit_lost(self):
        sender = self.make_sender()
        def lost(*args, **kwargs):
            raise OSError("unknown local receipt commit status")
        self.outbox.complete_once = lost
        self.assertEqual(sender.send_slots_once(self.offer_ref),
                         "UNKNOWN_NO_RETRY")
        self.assertEqual(len(self.http_calls), 1)
        self.assertEqual(sender.send_slots_once(self.offer_ref),
                         "ALREADY_ATTEMPTED")
        self.assertEqual(len(self.http_calls), 1)
        self.assertEqual(self.row()[0][2], "ATTEMPTED")

    def test_provider_id_rejected_unless_meta_accepted(self):
        self.assertEqual(self.claim(), "CLAIMED")
        self.assertEqual(self.outbox.complete_once(
            message_ref="ci-menu-1", outcome="REJECTED",
            provider_message_id="wamid.TEST.not-accepted"), "DENIED")
        self.assertEqual(self.outbox.complete_once(
            message_ref="ci-menu-1", outcome="UNKNOWN",
            provider_message_id="bad"), "DENIED")
        self.assertEqual(self.row()[0][2], "ATTEMPTED")
        self.assertEqual(self.outbox.complete_once(
            message_ref="ci-menu-1", outcome="REJECTED"), "RECORDED")

    def test_unconsented_run_never_calls_meta(self):
        sender = self.make_sender()
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs
                SET consent_current=FALSE WHERE run_id=%s""",
                (self.run,))
        self.assertEqual(sender.send_slots_once(self.offer_ref),
                         "DENIED")
        self.assertEqual(len(self.http_calls), 0)
        self.assertEqual(self.row(), [])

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
