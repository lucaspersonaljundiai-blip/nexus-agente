"""End-to-end private V6 admission on disposable PostgreSQL + fake Google.

No Render, no Meta delivery, no actual Google OAuth or patient message.
"""
import json
import os
import hmac
import hashlib
import unittest
from datetime import datetime, timedelta, timezone

from scripts.v6_independent_booking import Outcome
from scripts.v6_independent_gate import V6WriteGate
from scripts.v6_pg_ledger import V6PgStore
from scripts.v6_pg_offer_store import V6PgOfferStore
from scripts.v6_existing_whatsapp_choice_bridge import V6SelectedSlot
from scripts.v6_whatsapp_confirmation import V6SecondClick
from scripts.v6_reused_menus import V6Offer, build_v6_slot_menu
from scripts.v6_whatsapp_confirmation import build_confirmation_menu
from scripts.v6_signed_ingress import V6SignedIngress
from scripts.v6_pg_offer_store import StoredOffer
from scripts.v6_private_confirmed_executor import (
    confirmed_request, V6ConfirmedPrivateExecutor,
)
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, TestCalendarGrant, WriteIntent, HttpResponse,
    WRITE_SCOPE,
)

try:
    import psycopg
except ImportError:
    psycopg = None


class FakeGoogle:
    def __init__(self, intent):
        self.intent = intent
        self.event = None
        self.posts = 0
        self.on_request = None
        self.read_status = None

    def __call__(self, request):
        if callable(self.on_request):
            self.on_request(request)
        if request.method == "GET":
            if self.read_status is not None:
                return HttpResponse(self.read_status)
            return HttpResponse(200, self.event) if self.event else HttpResponse(404)
        if request.method == "POST":
            self.posts += 1
            i = self.intent
            self.event = {
                "id": i.event_id, "etag": '"v1"',
                "summary": "NEXUS - TESTE FICTICIO",
                "status": "confirmed", "transparency": "opaque",
                "extendedProperties": {"private": {
                    "nexusOwner": i.owner, "nexusIntent": i.fingerprint,
                }},
                "start": {"dateTime": i.start.isoformat()},
                "end": {"dateTime": i.end.isoformat()},
            }
            return HttpResponse(201, self.event)
        raise AssertionError("Unapproved provider method")


@unittest.skipUnless(psycopg and os.getenv("V6_TEST_DATABASE_DSN"),
                     "Exact disposable PostgreSQL CI database required")
class ConfirmedV6ExecutorIntegrationTests(unittest.TestCase):
    def setUp(self):
        dsn = os.environ["V6_TEST_DATABASE_DSN"]
        params = psycopg.conninfo.conninfo_to_dict(dsn)
        if any(params.get(k) != v for k, v in dict(
                host="localhost", port="5432", dbname="nexus_v6_ci",
                user="nexus_v6_ci").items()):
            self.fail("No persistent/customer database allowed")
        self.connect = lambda: psycopg.connect(
            dsn, autocommit=False, connect_timeout=5)
        self.connect_runtime = lambda: psycopg.connect(
            dsn, autocommit=False, connect_timeout=5,
            options="-c role=nexus_v6_runtime")
        self.now = datetime.now(timezone.utc)
        self.run_id = "nia-v6-private-ci01"
        self.clinic_id = "ci-clinic"
        self.calendar_id = "ci-calendar@example.com"
        self.allowed_sender = "5511999999999"
        self.phone_id = "123456789012345"
        self.app_secret = b"ci-test-app-secret-" + b"a" * 32
        self.digest_key = b"ci-test-digest-key-" + b"b" * 32
        self.sender_digest = hmac.new(
            self.digest_key,
            ("sender\0" + self.clinic_id + "\0" + self.allowed_sender).encode(),
            hashlib.sha256).hexdigest()
        self.first_digest = "b" * 64
        self.second_digest = "c" * 64
        self.offer_ref = "ci-offer-1"
        self.slot_id = "ci-slot-1"
        self.slot_start = (self.now + timedelta(hours=2)).replace(microsecond=0)
        self.expires = self.now + timedelta(minutes=10)
        with self.connect() as conn:
            conn.execute("""TRUNCATE nexus_v6_test.outbound_attempts, nexus_v6_test.offers, nexus_v6_test.leases,
                             nexus_v6_test.bookings, nexus_v6_test.runs""")
            conn.execute("""INSERT INTO nexus_v6_test.runs
                (run_id,clinic_id,calendar_id,opens_at,closes_at,
                 authority_until,fence_state,relay_enabled,
                 consent_current,calendar_exclusive)
                VALUES (%s,%s,%s,%s,%s,%s,'RUNNING',TRUE,TRUE,TRUE)""",
                (self.run_id, self.clinic_id, self.calendar_id,
                 self.now-timedelta(minutes=1),
                 self.now+timedelta(minutes=20),
                 self.now+timedelta(hours=1)))
            conn.execute("""INSERT INTO nexus_v6_test.offers
                (run_id,clinic_id,sender_digest,offer_ref,expires_at,options_json)
                VALUES (%s,%s,%s,%s,%s,%s::jsonb)""",
                (self.run_id, self.clinic_id, self.sender_digest,
                 self.offer_ref, self.expires,
                 json.dumps([[self.slot_id, self.slot_start.isoformat()]])))
        self.offers = V6PgOfferStore(
            self.connect_runtime, run_id=self.run_id, clinic_id=self.clinic_id,
            sender_digest=self.sender_digest)
        self.ledger = V6PgStore(
            self.connect_runtime, run_id=self.run_id, clinic_id=self.clinic_id,
            calendar_id=self.calendar_id)
        offer = V6Offer(
            self.run_id, self.clinic_id, self.sender_digest,
            self.offer_ref, self.expires,
            ((self.slot_id, self.slot_start.isoformat()),))
        self.req = confirmed_request(
            StoredOffer(offer, "CONFIRMED", self.slot_id,
                        self.first_digest, self.second_digest))
        assert self.req is not None
        self.intent = WriteIntent(
            self.clinic_id, self.calendar_id,
            "ci-professional", "ci-unit",
            self.req.run_id + ":" + self.req.operation_ref,
            self.req.operation_ref, "create",
            self.slot_start,
            self.slot_start+timedelta(minutes=30))
        self.google = FakeGoogle(self.intent)
        self.approved = [True]
        self.busy_blockers = ()
        self.google_busy_reads = [0]

        from scripts.v6_fresh_prewrite_availability import (
            V6FinalSlotReadAuthority)
        from nexus_integrado.nexus_adaptacao.rules import Slot
        from nexus_integrado.nexus_adaptacao.google_readonly import (
            GoogleBusySnapshot)

        def freshly_read_busy(calendar, professional, unit, start, end):
            self.google_busy_reads[0] += 1
            return GoogleBusySnapshot(
                calendar, professional, unit, start, end,
                datetime.now(timezone.utc), self.busy_blockers,
                "synthetic-fresh-busy")

        final_availability = V6FinalSlotReadAuthority(
            trusted_slot=Slot(
                self.slot_id, "dentistry-ci", "ci-professional", "ci-unit",
                self.slot_start, self.slot_start+timedelta(minutes=30),
                source_version="ci-rules-v1"),
            calendar_id=self.calendar_id,
            clock=lambda: datetime.now(timezone.utc),
            read_busy_fresh=freshly_read_busy,
            local_authority=lambda *args: self.approved[0])
        grant = TestCalendarGrant(
            self.clinic_id, self.calendar_id, "ci-professional", "ci-unit",
            self.now+timedelta(minutes=50), "fake-ci-token-not-real-credentials",
            (WRITE_SCOPE,), True)
        candidate = CalendarWriteCandidate(
            grant, transport=self.google, clock=lambda: self.now,
            prewrite_check=lambda intent: intent == self.intent)
        gate = V6WriteGate(
            self.now, self.now-timedelta(minutes=1),
            self.now+timedelta(minutes=20),
            self.now+timedelta(hours=1),
            self.run_id, self.calendar_id, "nexus_v6_test",
            True, True, True, True)
        self.executor = V6ConfirmedPrivateExecutor(
            offer_store=self.offers, ledger=self.ledger, gate=gate,
            candidate=candidate, intent_for_request=lambda req: self.intent,
            professional_authority=lambda req, proof:
                self.approved[0] and proof.state == "CONFIRMED",
            offer_ref=self.offer_ref,
            final_slot_authority=final_availability, enabled=True)

    def click_first(self):
        return self.offers.record_selection(V6SelectedSlot(
            self.run_id, self.clinic_id, self.sender_digest,
            self.first_digest, self.offer_ref, self.slot_id))

    def click_second(self):
        return self.offers.record_confirmation(V6SecondClick(
            self.run_id, self.clinic_id, self.sender_digest,
            self.offer_ref, self.slot_id,
            self.first_digest, self.second_digest))

    def booking_count(self):
        with self.connect() as conn:
            return conn.execute(
                "SELECT count(*) FROM nexus_v6_test.bookings").fetchone()[0]

    def signed_message(self, choice_id, message_id):
        payload = {
            "object": "whatsapp_business_account",
            "entry": [{"changes": [{"field": "messages", "value": {
                "messaging_product": "whatsapp",
                "metadata": {"phone_number_id": self.phone_id},
                "messages": [{"from": self.allowed_sender,
                              "id": message_id, "type": "interactive",
                              "interactive": {"type": "button_reply",
                                              "button_reply": {"id": choice_id}}}],
            }}]}],
        }
        raw = json.dumps(payload, separators=(",", ":")).encode()
        signature = "sha256=" + hmac.new(
            self.app_secret, raw, hashlib.sha256).hexdigest()
        return raw, signature

    def test_signed_meta_to_two_commits_then_private_calendar(self):
        ingress = V6SignedIngress(
            offers=self.offers, app_secret=self.app_secret,
            clinic_phone_ids={self.clinic_id: self.phone_id},
            test_phone_number_id=self.phone_id,
            allowed_sender=self.allowed_sender, digest_key=self.digest_key,
            enabled=True)
        original = self.offers.current(self.offer_ref)
        first_token = build_v6_slot_menu(
            original.offer, digest_key=self.digest_key)["choice_ids"][0]
        first_raw, first_sig = self.signed_message(
            first_token, "wamid.TEST.v6.first.001")
        self.assertEqual(
            ingress.receive(first_raw, "sha256=" + "0" * 64,
                            offer_ref=self.offer_ref, now=self.now), "DENIED")
        self.assertEqual(self.booking_count(), 0)
        self.assertEqual(
            ingress.receive(first_raw, first_sig,
                            offer_ref=self.offer_ref, now=self.now), "SELECTED")
        # Exact first-click redelivery is acknowledged idempotently, not
        # misclassified as a second click or allowed to change the slot.
        self.assertEqual(
            ingress.receive(first_raw, first_sig,
                            offer_ref=self.offer_ref, now=self.now),
            "SELECTION_REPLAY")
        self.assertEqual(self.executor.run_once(), Outcome.DENIED)
        self.assertEqual(self.google.posts, 0)
        selected = self.offers.current(self.offer_ref)
        second_token = build_confirmation_menu(
            selected.offer, selected.selected_slot,
            selected.selection_event_digest, digest_key=self.digest_key,
            now=self.now)["choice_ids"][0]
        second_raw, second_sig = self.signed_message(
            second_token, "wamid.TEST.v6.second.002")
        self.assertEqual(
            ingress.receive(second_raw, second_sig,
                            offer_ref=self.offer_ref, now=self.now),
            "CONFIRMED_CLICK")
        self.assertEqual(self.executor.run_once(), Outcome.CONFIRMED)
        self.assertEqual(
            ingress.receive(second_raw, second_sig,
                            offer_ref=self.offer_ref, now=self.now),
            "CONFIRMATION_REPLAY")
        # A delayed Meta retry of click 1 after click 2 remains an exact replay.
        self.assertEqual(
            ingress.receive(first_raw, first_sig,
                            offer_ref=self.offer_ref, now=self.now),
            "SELECTION_REPLAY")
        self.assertEqual(self.executor.run_once(), Outcome.CONFIRMED)
        self.assertEqual(self.booking_count(), 1)
        self.assertEqual(self.google.posts, 1)


    def make_held_attempt(self, *, write_attempted=True):
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(self.click_second(), "CONFIRMED_CLICK")
        self.assertEqual(self.ledger.claim_once(self.req), "CLAIMED")
        if write_attempted:
            self.assertTrue(self.ledger.mark_write_attempt_once(self.req))
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs
                SET fence_state='HOLD', relay_enabled=FALSE,
                    closes_at=CLOCK_TIMESTAMP()-INTERVAL '1 second'
                WHERE run_id=%s""", (self.run_id,))
            conn.execute("""UPDATE nexus_v6_test.offers
                SET expires_at=CLOCK_TIMESTAMP()-INTERVAL '1 second'
                WHERE run_id=%s""", (self.run_id,))

    def seed_matching_remote_event(self):
        intent = self.intent
        self.google.event = {
            "id": intent.event_id, "etag": '"v1"',
            "summary": "NEXUS - TESTE FICTICIO", "status": "confirmed",
            "transparency": "opaque",
            "extendedProperties": {"private": {
                "nexusOwner": intent.owner,
                "nexusIntent": intent.fingerprint}},
            "start": {"dateTime": intent.start.isoformat()},
            "end": {"dateTime": intent.end.isoformat()},
        }

    def expired_receipt_reader(self, *, approved=lambda req, proof: True):
        from scripts.v6_private_receipt_reconciliation import (
            V6ExpiredReceiptReconciler)
        return V6ExpiredReceiptReconciler(
            connect=self.connect_runtime,
            ledger=self.ledger, candidate=self.executor._candidate,
            intent_for_request=lambda req: self.intent,
            offer_ref=self.offer_ref,
            operator_reconcile_authority=approved,
            enabled=True)

    def test_expired_hold_reconciles_matching_event_without_second_post(self):
        from scripts.v6_pg_lifecycle import V6PgLifecycle
        self.make_held_attempt()
        self.assertIsNone(self.offers.current(self.offer_ref))
        self.seed_matching_remote_event()
        reader = self.expired_receipt_reader()
        self.assertEqual(reader.reconcile_once(), "VERIFIED")
        self.assertEqual(reader.reconcile_once(), "VERIFIED")
        self.assertEqual(self.google.posts, 0)
        with self.connect() as conn:
            receipt = conn.execute("""SELECT state,event_id
                FROM nexus_v6_test.bookings WHERE run_id=%s""",
                (self.run_id,)).fetchone()
        self.assertEqual(receipt, ("CONFIRMED", self.intent.event_id))
        lifecycle = V6PgLifecycle(self.connect)
        self.assertTrue(lifecycle.close_resolved_once(self.run_id))
        self.assertEqual(lifecycle.status(self.run_id)["fence_state"], "CLOSED")

    def test_expired_hold_unknown_google_stays_pending_no_new_write(self):
        self.make_held_attempt()
        reader = self.expired_receipt_reader()
        self.assertEqual(reader.reconcile_once(), "PENDING_RECONCILIATION")
        self.assertEqual(self.google.posts, 0)
        with self.connect() as conn:
            receipt = conn.execute("""SELECT state,event_id
                FROM nexus_v6_test.bookings WHERE run_id=%s""",
                (self.run_id,)).fetchone()
        self.assertEqual(receipt, ("WRITE_ATTEMPTED", None))

    def test_expired_hold_mismatched_google_event_cannot_confirm(self):
        self.make_held_attempt()
        self.seed_matching_remote_event()
        self.google.event["extendedProperties"]["private"]["nexusOwner"] = "wrong-owner"
        self.assertEqual(self.expired_receipt_reader().reconcile_once(),
                         "PENDING_RECONCILIATION")
        self.assertEqual(self.google.posts, 0)

    def test_expired_hold_revoked_operator_cannot_reconcile(self):
        self.make_held_attempt()
        self.seed_matching_remote_event()
        self.assertEqual(self.expired_receipt_reader(
            approved=lambda req, proof: False).reconcile_once(), "DENIED")
        self.assertEqual(self.google.posts, 0)

    def test_expired_hold_active_lease_blocks_receipt(self):
        self.make_held_attempt()
        self.seed_matching_remote_event()
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.leases
                (run_id, lease_ref, state) VALUES
                (%s, 'v6-io-ci-test-lease', 'ACTIVE')""", (self.run_id,))
        self.assertEqual(self.expired_receipt_reader().reconcile_once(), "DENIED")
        self.assertEqual(self.google.posts, 0)

    def test_no_provider_attempt_cannot_be_reconciled(self):
        self.make_held_attempt(write_attempted=False)
        self.seed_matching_remote_event()
        self.assertEqual(self.expired_receipt_reader().reconcile_once(), "DENIED")
        self.assertEqual(self.google.posts, 0)

    def test_private_composition_reconciles_hold_without_restarting(self):
        from scripts.v6_private_run_controller import V6RunController
        from scripts.v6_private_pilot_composition import V6PrivatePilotComposition
        self.make_held_attempt()
        self.seed_matching_remote_event()
        ingress = V6SignedIngress(
            offers=self.offers, app_secret=self.app_secret,
            clinic_phone_ids={self.clinic_id: self.phone_id},
            test_phone_number_id=self.phone_id,
            allowed_sender=self.allowed_sender, digest_key=self.digest_key,
            enabled=True)
        run_control = V6RunController(
            self.connect, run_id=self.run_id, clinic_id=self.clinic_id,
            calendar_id=self.calendar_id,
            operator_start_authority=lambda _: False,
            operator_stop_authority=lambda _: True)
        composed = V6PrivatePilotComposition(
            run_controller=run_control, offer_store=self.offers,
            ingress=ingress, executor=self.executor,
            reconciler=self.expired_receipt_reader(), enabled=True)
        self.assertEqual(composed.start_once(), "DENIED")
        self.assertEqual(composed.process_confirmed_once(), Outcome.DENIED)
        self.assertEqual(composed.reconcile_held_once(), "VERIFIED")
        self.assertEqual(self.google.posts, 0)
        with self.connect() as conn:
            state = conn.execute("""SELECT fence_state,relay_enabled FROM
                nexus_v6_test.runs WHERE run_id=%s""",
                (self.run_id,)).fetchone()
        self.assertEqual(state, ("HOLD", False))

    def test_complete_fake_meta_outbound_wsgi_two_clicks_and_google_once(self):
        """Synthetic full V6 loop, no real Meta/Google network or Render DB."""
        import io
        from scripts.v6_private_run_controller import V6RunController
        from scripts.v6_private_pilot_composition import V6PrivatePilotComposition
        from scripts.v6_pg_meta_outbox import V6PgMetaOutbox
        from scripts.v6_private_meta_menu_sender import V6PrivateMenuSender
        from scripts.v6_meta_test_transport import V6MetaTestTransport
        from scripts.v6_meta_webhook_wsgi import make_v6_meta_wsgi

        sent_payloads = []
        class FakeMetaHTTP:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self, n):
                return json.dumps({"messages":[{
                    "id":"wamid.TEST.loop."+str(len(sent_payloads))}]}).encode()
        def fake_meta_transport(request, *, timeout):
            sent_payloads.append(json.loads(request.data))
            return FakeMetaHTTP()

        ingress = V6SignedIngress(
            offers=self.offers, app_secret=self.app_secret,
            clinic_phone_ids={self.clinic_id:self.phone_id},
            test_phone_number_id=self.phone_id,
            allowed_sender=self.allowed_sender,digest_key=self.digest_key,
            enabled=True)
        outbox = V6PgMetaOutbox(
            self.connect_runtime, run_id=self.run_id,
            clinic_id=self.clinic_id, sender_digest=self.sender_digest,
            digest_key=self.digest_key, enabled=True,
            private_send_authority=lambda *args: self.approved[0])
        transport = V6MetaTestTransport(
            access_token="ci-fabricated-meta-token-"+"k"*48,
            graph_version="v22.0",test_phone_number_id=self.phone_id,
            allowed_recipient=self.allowed_sender,
            opener=fake_meta_transport,enabled=True)
        sender = V6PrivateMenuSender(
            offers=self.offers,outbox=outbox,meta=transport,
            digest_key=self.digest_key,allowed_recipient=self.allowed_sender,
            clock=lambda:self.now,operator_authority=lambda *args:
                self.approved[0],enabled=True)
        controller = V6RunController(
            self.connect,run_id=self.run_id,clinic_id=self.clinic_id,
            calendar_id=self.calendar_id,
            operator_start_authority=lambda _:True,
            operator_stop_authority=lambda _:True)
        composed = V6PrivatePilotComposition(
            run_controller=controller,offer_store=self.offers,
            ingress=ingress,executor=self.executor,
            menu_sender=sender,enabled=True)
        app=make_v6_meta_wsgi(
            composed,offer_ref=self.offer_ref,
            verify_token="ci-only-meta-challenge-"+"z"*38,enabled=True)
        def post_meta(raw,sig):
            statuses=[]
            envelope={
                "REQUEST_METHOD":"POST","PATH_INFO":"/webhooks/whatsapp",
                "HTTP_X_HUB_SIGNATURE_256":sig,
                "CONTENT_LENGTH":str(len(raw)),
                "wsgi.input":io.BytesIO(raw)}
            b"".join(app(envelope,lambda status,headers:
                         statuses.append(status)))
            return statuses[0]

        self.assertEqual(composed.send_slots_once(self.offer_ref),
                         "ACCEPTED_BY_META")
        self.assertEqual(len(sent_payloads),1)
        first_id = sent_payloads[0]["interactive"]["action"]["buttons"][0]["reply"]["id"]
        first_raw,first_sig=self.signed_message(
            first_id,"wamid.TEST.full-v6-first")
        self.assertTrue(post_meta(first_raw,first_sig).startswith("200 "))
        self.assertEqual(composed.process_confirmed_once(), Outcome.DENIED)
        self.assertEqual(composed.send_confirmation_once(self.offer_ref),
                         "ACCEPTED_BY_META")
        second_id=sent_payloads[1]["interactive"]["action"]["buttons"][0]["reply"]["id"]
        self.assertNotEqual(first_id,second_id)
        second_raw,second_sig=self.signed_message(
            second_id,"wamid.TEST.full-v6-second")
        self.assertTrue(post_meta(second_raw,second_sig).startswith("200 "))
        self.assertEqual(composed.process_confirmed_once(),Outcome.CONFIRMED)
        self.assertTrue(post_meta(first_raw,first_sig).startswith("200 "))
        self.assertTrue(post_meta(second_raw,second_sig).startswith("200 "))
        self.assertEqual(composed.process_confirmed_once(),Outcome.CONFIRMED)
        self.assertEqual(composed.send_slots_once(self.offer_ref),"DENIED")
        self.assertEqual(len(sent_payloads),2)
        self.assertEqual(self.google.posts,1)
        self.assertEqual(self.booking_count(),1)
        with self.connect() as conn:
            states=conn.execute("""SELECT state FROM
                nexus_v6_test.outbound_attempts WHERE run_id=%s
                ORDER BY menu_kind""",(self.run_id,)).fetchall()
        self.assertEqual(states,[("ACCEPTED",),("ACCEPTED",)])

    def test_real_wsgi_signed_meta_two_clicks_reaches_private_executor_once(self):
        """WSGI -> HMAC Meta -> durable two clicks -> synthetic Calendar."""
        import io
        from scripts.v6_private_run_controller import V6RunController
        from scripts.v6_private_pilot_composition import V6PrivatePilotComposition
        from scripts.v6_meta_webhook_wsgi import make_v6_meta_wsgi

        ingress = V6SignedIngress(
            offers=self.offers, app_secret=self.app_secret,
            clinic_phone_ids={self.clinic_id: self.phone_id},
            test_phone_number_id=self.phone_id,
            allowed_sender=self.allowed_sender, digest_key=self.digest_key,
            enabled=True)
        control = V6RunController(
            self.connect, run_id=self.run_id, clinic_id=self.clinic_id,
            calendar_id=self.calendar_id,
            operator_start_authority=lambda _: True,
            operator_stop_authority=lambda _: True)
        composition = V6PrivatePilotComposition(
            run_controller=control, offer_store=self.offers,
            ingress=ingress, executor=self.executor, enabled=True)
        app = make_v6_meta_wsgi(
            composition, offer_ref=self.offer_ref,
            verify_token="ci-meta-verify-"+"k"*40, enabled=True)

        def post(body, signature):
            status = []
            env = {
                "REQUEST_METHOD": "POST",
                "PATH_INFO": "/webhooks/whatsapp",
                "CONTENT_LENGTH": str(len(body)),
                "HTTP_X_HUB_SIGNATURE_256": signature,
                "wsgi.input": io.BytesIO(body)}
            response = b"".join(app(
                env, lambda s, headers: status.append(s)))
            return status[0], response

        original = self.offers.current(self.offer_ref)
        first_token = build_v6_slot_menu(
            original.offer, digest_key=self.digest_key)["choice_ids"][0]
        first_raw, first_sig = self.signed_message(
            first_token, "wamid.TEST.wsgi.first")
        self.assertTrue(post(first_raw, "sha256="+"0"*64)[0].startswith("403 "))
        self.assertTrue(post(first_raw, first_sig)[0].startswith("200 "))
        self.assertTrue(post(first_raw, first_sig)[0].startswith("200 "))
        self.assertEqual(composition.process_confirmed_once(), Outcome.DENIED)
        self.assertEqual(self.google.posts, 0)

        selected = self.offers.current(self.offer_ref)
        second_token = build_confirmation_menu(
            selected.offer, selected.selected_slot,
            selected.selection_event_digest,
            digest_key=self.digest_key, now=self.now)["choice_ids"][0]
        second_raw, second_sig = self.signed_message(
            second_token, "wamid.TEST.wsgi.second")
        self.assertTrue(post(second_raw, second_sig)[0].startswith("200 "))
        self.assertTrue(post(second_raw, second_sig)[0].startswith("200 "))
        self.assertTrue(post(first_raw, first_sig)[0].startswith("200 "))
        self.assertEqual(composition.process_confirmed_once(), Outcome.CONFIRMED)
        self.assertEqual(composition.process_confirmed_once(), Outcome.CONFIRMED)
        self.assertEqual(self.google.posts, 1)
        self.assertEqual(self.booking_count(), 1)

    def test_composition_sends_real_meta_button_shapes_once_without_google(self):
        import io
        from scripts.v6_private_run_controller import V6RunController
        from scripts.v6_private_pilot_composition import V6PrivatePilotComposition
        from scripts.v6_pg_meta_outbox import V6PgMetaOutbox
        from scripts.v6_private_meta_menu_sender import V6PrivateMenuSender
        from scripts.v6_meta_test_transport import V6MetaTestTransport
        V6_CI_PHONE_ID = self.phone_id

        class ProviderResponse:
            status = 200
            def __init__(self, n):
                self.n = n
            def __enter__(self):
                return self
            def __exit__(self, *_):
                return False
            def read(self, n):
                return json.dumps({"messages": [{
                    "id": "wamid.TEST.compose." + str(self.n)}]}).encode()

        posts = []
        def no_network_meta(request, *, timeout):
            posts.append(json.loads(request.data))
            return ProviderResponse(len(posts))
        ingress = V6SignedIngress(
            offers=self.offers, app_secret=self.app_secret,
            clinic_phone_ids={self.clinic_id: V6_CI_PHONE_ID},
            test_phone_number_id=V6_CI_PHONE_ID,
            allowed_sender=self.allowed_sender, digest_key=self.digest_key,
            enabled=True)
        outbox = V6PgMetaOutbox(
            self.connect_runtime, run_id=self.run_id,
            clinic_id=self.clinic_id, sender_digest=self.sender_digest,
            digest_key=self.digest_key,
            private_send_authority=lambda *args: True, enabled=True)
        meta = V6MetaTestTransport(
            access_token="fabricated-ci-meta-token-"+"k"*48,
            graph_version="v22.0",
            test_phone_number_id=V6_CI_PHONE_ID,
            allowed_recipient=self.allowed_sender,
            opener=no_network_meta, enabled=True)
        sender = V6PrivateMenuSender(
            offers=self.offers, outbox=outbox, meta=meta,
            digest_key=self.digest_key,
            allowed_recipient=self.allowed_sender,
            clock=lambda: self.now,
            operator_authority=lambda *args: True, enabled=True)
        control = V6RunController(
            self.connect, run_id=self.run_id, clinic_id=self.clinic_id,
            calendar_id=self.calendar_id,
            operator_start_authority=lambda _: True,
            operator_stop_authority=lambda _: True)
        composed = V6PrivatePilotComposition(
            run_controller=control, offer_store=self.offers,
            ingress=ingress, executor=self.executor,
            menu_sender=sender, enabled=True)
        self.assertEqual(composed.send_slots_once(self.offer_ref),
                         "ACCEPTED_BY_META")
        self.assertEqual(composed.send_slots_once(self.offer_ref),
                         "ALREADY_ATTEMPTED")
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(composed.send_confirmation_once(self.offer_ref),
                         "ACCEPTED_BY_META")
        self.assertEqual(composed.send_confirmation_once(self.offer_ref),
                         "ALREADY_ATTEMPTED")
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0]["interactive"]["type"], "button")
        self.assertEqual(posts[1]["interactive"]["type"], "button")
        self.assertNotEqual(
            posts[0]["interactive"]["action"]["buttons"][0]["reply"]["id"],
            posts[1]["interactive"]["action"]["buttons"][0]["reply"]["id"])
        self.assertEqual(self.google.posts, 0)
        self.assertEqual(self.booking_count(), 0)
        sender._recipient = "5511888888888"
        with self.assertRaises(PermissionError):
            V6PrivatePilotComposition(
                run_controller=control, offer_store=self.offers,
                ingress=ingress, executor=self.executor,
                menu_sender=sender, enabled=True)

    def test_private_composition_wires_two_clicks_without_public_start(self):
        from scripts.v6_private_run_controller import V6RunController
        from scripts.v6_private_pilot_composition import V6PrivatePilotComposition
        ingress = V6SignedIngress(
            offers=self.offers, app_secret=self.app_secret,
            clinic_phone_ids={self.clinic_id: self.phone_id},
            test_phone_number_id=self.phone_id,
            allowed_sender=self.allowed_sender, digest_key=self.digest_key,
            enabled=True)
        run_control = V6RunController(
            self.connect, run_id=self.run_id, clinic_id=self.clinic_id,
            calendar_id=self.calendar_id,
            operator_start_authority=lambda _: True,
            operator_stop_authority=lambda _: True)
        composition = V6PrivatePilotComposition(
            run_controller=run_control, offer_store=self.offers,
            ingress=ingress, executor=self.executor, enabled=True)
        self.assertEqual(composition.start_once(), "ALREADY_RUNNING")
        self.assertEqual(composition.process_confirmed_once(), Outcome.DENIED)
        current = self.offers.current(self.offer_ref)
        self.assertEqual(composition.issue_offer_once(
            current.offer, digest_key=self.digest_key,
            fresh_availability_approval=lambda offer: True),
            "OFFER_REPLAY")
        first_token = build_v6_slot_menu(
            current.offer, digest_key=self.digest_key)["choice_ids"][0]
        first_raw, first_signature = self.signed_message(
            first_token, "wamid.TEST.composed.first")
        self.assertEqual(composition.receive_click(
            first_raw, first_signature, offer_ref=self.offer_ref,
            now=self.now), "SELECTED")
        self.assertEqual(composition.process_confirmed_once(), Outcome.DENIED)
        selected = self.offers.current(self.offer_ref)
        second_token = build_confirmation_menu(
            selected.offer, selected.selected_slot,
            selected.selection_event_digest,
            digest_key=self.digest_key, now=self.now)["choice_ids"][0]
        second_raw, second_signature = self.signed_message(
            second_token, "wamid.TEST.composed.second")
        self.assertEqual(composition.receive_click(
            second_raw, second_signature, offer_ref=self.offer_ref,
            now=self.now), "CONFIRMED_CLICK")
        self.assertEqual(composition.process_confirmed_once(), Outcome.CONFIRMED)
        self.assertEqual(composition.process_confirmed_once(), Outcome.CONFIRMED)
        self.assertEqual(self.google.posts, 1)
        self.assertEqual(self.booking_count(), 1)
        self.assertEqual(composition.hold_once(), "HELD")
        self.assertEqual(composition.process_confirmed_once(), Outcome.DENIED)
        self.assertEqual(self.google.posts, 1)

    def test_private_composition_disabled_by_default(self):
        from scripts.v6_private_run_controller import V6RunController
        from scripts.v6_private_pilot_composition import V6PrivatePilotComposition
        ingress = V6SignedIngress(
            offers=self.offers, app_secret=self.app_secret,
            clinic_phone_ids={self.clinic_id: self.phone_id},
            test_phone_number_id=self.phone_id,
            allowed_sender=self.allowed_sender, digest_key=self.digest_key,
            enabled=True)
        run_control = V6RunController(
            self.connect, run_id=self.run_id, clinic_id=self.clinic_id,
            calendar_id=self.calendar_id,
            operator_start_authority=lambda _: True,
            operator_stop_authority=lambda _: True)
        composition = V6PrivatePilotComposition(
            run_controller=run_control, offer_store=self.offers,
            ingress=ingress, executor=self.executor)
        self.assertEqual(composition.start_once(), "DENIED")
        self.assertEqual(composition.process_confirmed_once(), Outcome.DENIED)
        self.assertEqual(composition.hold_once(), "DENIED")
        self.assertEqual(self.google.posts, 0)

    def test_google_slot_filled_after_two_clicks_never_marks_attempt(self):
        from nexus_integrado.nexus_adaptacao.rules import Appointment
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(self.click_second(), "CONFIRMED_CLICK")
        self.busy_blockers = (Appointment(
            "other-operation", "synthetic", "ci-professional", "ci-unit",
            self.slot_start+timedelta(minutes=5),
            self.slot_start+timedelta(minutes=25)),)
        self.assertEqual(self.executor.run_once(), Outcome.DENIED)
        self.assertEqual(self.google.posts, 0)
        self.assertEqual(self.google_busy_reads[0], 1)
        with self.connect() as conn:
            row = conn.execute("""SELECT state,write_attempted_at
                FROM nexus_v6_test.bookings WHERE run_id=%s""",
                (self.run_id,)).fetchone()
        self.assertEqual(row, ("CLAIMED", None))

    def test_google_slot_filled_between_get_and_post_never_writes(self):
        from nexus_integrado.nexus_adaptacao.rules import Appointment
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(self.click_second(), "CONFIRMED_CLICK")
        gets = [0]
        def external_booking_during_get(request):
            if request.method != "GET":
                return
            gets[0] += 1
            if gets[0] == 2:
                # Provider's own deterministic event ID is still absent,
                # but somebody else has occupied this exact time window.
                self.busy_blockers = (Appointment(
                    "concurrent-booking", "synthetic", "ci-professional",
                    "ci-unit", self.slot_start,
                    self.slot_start + timedelta(minutes=30)),)
        self.google.on_request = external_booking_during_get
        self.assertEqual(self.executor.run_once(), Outcome.PENDING)
        self.assertEqual(gets[0], 2)
        self.assertGreaterEqual(self.google_busy_reads[0], 2)
        self.assertEqual(self.google.posts, 0)
        with self.connect() as conn:
            state = conn.execute("""SELECT state FROM
                nexus_v6_test.bookings WHERE run_id=%s""",
                (self.run_id,)).fetchone()[0]
        self.assertEqual(state, "WRITE_ATTEMPTED")

    def test_google_busy_read_failure_before_attempt_blocks_booking(self):
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(self.click_second(), "CONFIRMED_CLICK")
        self.executor._availability._read = lambda *args: (
            (_ for _ in ()).throw(OSError("Google not available")))
        self.assertEqual(self.executor.run_once(), Outcome.DENIED)
        self.assertEqual(self.google.posts, 0)
        with self.connect() as conn:
            row = conn.execute("""SELECT state,write_attempted_at FROM
                nexus_v6_test.bookings WHERE run_id=%s""",
                (self.run_id,)).fetchone()
        self.assertEqual(row, ("CLAIMED", None))

    def test_no_booking_before_both_clicks(self):
        self.assertEqual(self.executor.run_once(), Outcome.DENIED)
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(self.executor.run_once(), Outcome.DENIED)
        self.assertEqual(self.booking_count(), 0)
        self.assertEqual(self.google.posts, 0)

    def test_two_clicks_one_calendar_post_even_after_retry(self):
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(self.click_second(), "CONFIRMED_CLICK")
        self.assertEqual(self.executor.run_once(), Outcome.CONFIRMED)
        self.assertEqual(self.executor.run_once(), Outcome.CONFIRMED)
        self.assertEqual(self.google.posts, 1)
        self.assertEqual(self.booking_count(), 1)

    def test_calendar_time_mismatch_never_claims_or_posts(self):
        """Two valid clicks cannot authorize a different appointment time."""
        from dataclasses import replace
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(self.click_second(), "CONFIRMED_CLICK")
        wrong = replace(self.intent,
                        start=self.intent.start + timedelta(minutes=15),
                        end=self.intent.end + timedelta(minutes=15))
        self.executor._resolve = lambda req: wrong
        self.assertEqual(self.executor.run_once(), Outcome.DENIED)
        self.assertEqual(self.booking_count(), 0)
        self.assertEqual(self.google.posts, 0)

    def test_offer_time_changed_during_remote_get_blocks_post(self):
        """A stale offered-time snapshot cannot authorize Calendar WRITE."""
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(self.click_second(), "CONFIRMED_CLICK")
        seen = [0]

        def alter_selected_time_after_first_get(request):
            if request.method == "GET":
                seen[0] += 1
                if seen[0] == 1:
                    changed = (self.slot_start + timedelta(hours=1)).isoformat()
                    with self.connect() as conn:
                        conn.execute("""UPDATE nexus_v6_test.offers
                            SET options_json=%s::jsonb
                            WHERE run_id=%s AND offer_ref=%s""",
                            (json.dumps([[self.slot_id, changed]]),
                             self.run_id, self.offer_ref))

        self.google.on_request = alter_selected_time_after_first_get
        # Fresh pre-attempt authorization now denies the changed slot
        # BEFORE marking an irreversible Google provider attempt.
        self.assertEqual(self.executor.run_once(), Outcome.DENIED)
        self.assertEqual(seen[0], 1)
        self.assertEqual(self.booking_count(), 1)
        self.assertEqual(self.google.posts, 0)
        with self.connect() as conn:
            state, attempted = conn.execute(
                "SELECT state,write_attempted_at FROM nexus_v6_test.bookings WHERE run_id=%s",
                (self.run_id,)).fetchone()
        self.assertEqual((state, attempted), ("CLAIMED", None))

    def test_non_iso_offer_time_is_rejected_before_claim(self):
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(self.click_second(), "CONFIRMED_CLICK")
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.offers
                SET options_json=%s::jsonb
                WHERE run_id=%s AND offer_ref=%s""",
                (json.dumps([[self.slot_id, "amanha as 9h"]]),
                 self.run_id, self.offer_ref))
        self.assertEqual(self.executor.run_once(), Outcome.DENIED)
        self.assertEqual(self.google.posts, 0)
        self.assertEqual(self.booking_count(), 0)

    def test_professional_authority_is_required(self):
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(self.click_second(), "CONFIRMED_CLICK")
        self.approved[0] = False
        self.assertEqual(self.executor.run_once(), Outcome.DENIED)
        self.assertEqual(self.google.posts, 0)
        self.assertEqual(self.booking_count(), 0)

    def test_expired_offer_or_revoked_relay_blocks_booking(self):
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(self.click_second(), "CONFIRMED_CLICK")
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.offers
                SET expires_at=CLOCK_TIMESTAMP()-INTERVAL '1 second'
                WHERE run_id=%s""", (self.run_id,))
        self.assertEqual(self.executor.run_once(), Outcome.DENIED)
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.offers
                SET expires_at=CLOCK_TIMESTAMP()+INTERVAL '5 minutes'
                WHERE run_id=%s""", (self.run_id,))
            conn.execute("""UPDATE nexus_v6_test.runs
                SET relay_enabled=FALSE WHERE run_id=%s""",
                (self.run_id,))
        self.assertEqual(self.executor.run_once(), Outcome.DENIED)
        self.assertEqual(self.google.posts, 0)

    def test_revocation_between_google_get_and_post(self):
        self.assertEqual(self.click_first(), "SELECTED")
        self.assertEqual(self.click_second(), "CONFIRMED_CLICK")
        seen = [0]

        def revoke_after_second_get(request):
            if request.method == "GET":
                seen[0] += 1
                if seen[0] == 2:
                    self.approved[0] = False

        self.google.on_request = revoke_after_second_get
        self.assertEqual(self.executor.run_once(), Outcome.PENDING)
        self.assertEqual(seen[0], 2)
        self.assertEqual(self.google.posts, 0)
        self.assertEqual(self.booking_count(), 1)
        self.assertEqual(self.executor.run_once(), Outcome.DENIED)


if __name__ == "__main__":
    unittest.main()
