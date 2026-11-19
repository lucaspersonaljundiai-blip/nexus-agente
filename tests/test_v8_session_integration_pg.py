"""Real PG session/protocol/coordinator/evidence composition; no provider I/O.

Run serially, only against v7_disposable. The existing PG fixture is composed,
not inherited or exported as a TestCase, so its complete suite is not repeated.
Only the Meta transport and Calendar provider are synthetic ports. They never
construct a production provider or a network client.
"""
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import hmac
import json
import os
from types import SimpleNamespace
import unittest

from scripts.v6_independent_booking import Request
from scripts.v8_session_evidence import verify_booking_evidence
from scripts.v8_session_image import IMAGE_SHA
from scripts.v8_session_presentation import presentation_event_ref, resolve_presentation
from scripts.v8_session_protocol import build_message, inspect_incoming
from scripts.v8_session_worker import SessionCoordinator, authorize_booking
from tests import test_v8_session_store as pg_fixture


_DSN = os.environ.get("NEXUS_V7_DISPOSABLE_TEST_DSN")
_SECRET = b"synthetic-v8-pg-meta-signature-secret"
_RUN = "nia-v6-v7-epoch-" + "d" * 24
_OPERATION = "v8book-synthetic-pg-composition"
_EPOCH = "v8epoch-synthetic-pg-composition"


class _MetaPort:
    def __init__(self, case):
        self.case, self.calls = case, []

    def send_session_once(self, payload, *, session, kind, digest_key, presentation=None):
        case = self.case
        plan = build_message(session, kind, digest_key, pg_fixture.BINDING["patient_sender"],
                             presentation=presentation)
        case.assertEqual(payload, plan["payload"])
        attempts = [m for m in case.store.list_messages(pg_fixture.SESSION, with_presentation=True)
                    if m["message_key"] == plan["message_key"] and m["state"] == "ATTEMPTED"]
        case.assertEqual(len(attempts), 1, "Meta port requires a real committed PG send claim")
        case.assertIsNotNone(attempts[0]["attempted_at"])
        case.assertEqual(attempts[0]["payload"], payload)
        case.assertEqual(attempts[0]["actions"], plan["actions"])
        case.assertEqual(resolve_presentation(attempts[0], session_id=pg_fixture.SESSION,
                                              digest_key=digest_key), presentation)
        recorded = case.db.sql("SELECT event_kind,data_json FROM nexus_v7_test.v8_session_events "
            "WHERE session_id=%s AND event_ref=%s",
            (pg_fixture.SESSION, presentation_event_ref(plan["message_key"])))
        if presentation is None:
            case.assertEqual(recorded, [])
        else:
            case.assertEqual(recorded, [("MESSAGE_PRESENTATION", dict(
                message_key=plan["message_key"], presentation=presentation,
                presentation_hmac=plan["presentation_hmac"]))],
                "The immutable presentation must be committed before the synthetic send")
        self.calls.append(kind)
        return SimpleNamespace(state="ACCEPTED", provider_id="wamid.synthetic-v8pg-prompt-" + str(len(self.calls)))


class _ImagePort:
    """Pure media-resolution fixture; no registry connection or metadata GET."""
    def __init__(self, case):
        self.calls, self.available = 0, True
        self.descriptor = dict(version=1, asset_sha256=IMAGE_SHA, media_id="123456789012345",
            expires_at=(case.clock() + timedelta(minutes=20)).isoformat(
                timespec="microseconds").replace("+00:00", "Z"))

    def resolve(self):
        self.calls += 1
        if not self.available:
            raise AssertionError("A saved plan must not resolve media again")
        return deepcopy(self.descriptor)


class _CalendarPort:
    """Check real admission, then emulate an acknowledged synthetic receipt."""
    def __init__(self, case):
        self.case, self.calls, self.authorizations = case, [], []
        self.defer = False

    def availability(self, candidates):
        return dict(status="AVAILABLE", slots=deepcopy(candidates), checked_at=self.case.clock().isoformat())

    def refresh_if_eligible(self, session_id):
        raise AssertionError("This composition must not refresh any credential")

    def request(self, snapshot):
        return Request(_RUN, snapshot["clinic_id"], _OPERATION, snapshot["state"]["selected_slot"])

    def authorize(self, snapshot):
        return authorize_booking(self.case.store, snapshot, self.request(snapshot),
            app_secret=_SECRET, digest_key=pg_fixture.KEY, now=self.case.clock())

    def claim(self, snapshot):
        case = self.case
        selected = next(o for o in snapshot["state"]["options"] if o["slot_id"] == snapshot["state"]["selected_slot"])
        config = dict(run_id=_RUN, operation_ref=_OPERATION, session_binding_hash=snapshot["binding_hash"],
                      selected_slot=deepcopy(selected))
        epoch = case.store.claim_epoch(pg_fixture.SESSION, epoch_id=_EPOCH, purpose="BOOKING", config=config)
        case.assertEqual(epoch["status"], "CLAIMED", epoch)
        result = case.store.claim_booking_once(pg_fixture.SESSION, expected_revision=snapshot["revision"],
            booking_run_id=_RUN, operation_ref=_OPERATION, event_ref="synthetic-global-booking-claim")
        case.assertEqual(result["status"], "CLAIMED", result)
        return result["session"]

    def book(self, snapshot):
        case = self.case
        self.calls.append(deepcopy(snapshot))
        case.assertEqual(snapshot["phase"], "APPROVED")
        if self.defer:
            # Leave the real request approved so the negative test can inspect
            # admission before any global claim. This is not a provider attempt.
            return {"status": "ACCESS_RENEWAL_REQUIRED"}
        self.authorizations.append(self.authorize(snapshot))
        case.assertFalse(self.authorizations[-1], "Signed approval alone must not replace the global claim")
        claimed = self.claim(snapshot)
        case.assertTrue(verify_booking_evidence(case.store, claimed, app_secret=_SECRET,
                                               digest_key=pg_fixture.KEY, now=case.clock()))
        self.authorizations.append(self.authorize(claimed))
        case.assertTrue(self.authorizations[-1], "Real PG claim and signed canonical evidence must authorize")
        final = case.store.finish_booking_once(pg_fixture.SESSION, outcome="CONFIRMED",
            provider_id="synthetic-v8pg-calendar-event", event_ref="synthetic-global-booking-receipt")
        case.assertEqual(final["status"], "RECORDED", final)
        # No V6 run is provisioned in this provider fixture. Close only its
        # synthetic session journal via the permitted cleanup transition.
        case.assertEqual(case.store.record_epoch(pg_fixture.SESSION, _EPOCH,
            phase="STOP_ATTEMPTED")["status"], "RECORDED")
        case.assertEqual(case.store.record_epoch(pg_fixture.SESSION, _EPOCH,
            phase="CLOSED", outcome="SYNTHETIC_CONFIRMED")["status"], "RECORDED")
        return {"status": "CONFIRMED"}


@unittest.skipUnless(_DSN, "Disposable PostgreSQL DSN not configured")
class SessionIntegrationPgTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        if _DSN != pg_fixture.DSN:
            raise RuntimeError("Disposable fixture connection mismatch")
        # Refuse every other database before invoking fixture migrations, role
        # checks or the fixture's TRUNCATE. Never print the connection string.
        with psycopg.connect(_DSN, autocommit=True) as conn:
            if conn.execute("SELECT current_database()").fetchone() != ("v7_disposable",):
                raise RuntimeError("Refusing non-disposable integration database")
        pg_fixture.SessionPgTests.setUpClass()

    def setUp(self):
        self.db = pg_fixture.SessionPgTests(methodName="runTest")
        self.db.setUp()
        self.assertEqual(self.db.adopt()["status"], "ADOPTED")
        self.store = self.db.store()
        # Database wall clock, with actual DB attempted_at and second-precision
        # Meta message timestamps: no frozen or advanced time in this suite.
        self.clock = self.db.now
        self.meta, self.calendar = _MetaPort(self), _CalendarPort(self)
        self.image_authority = None
        self.inputs = []
        self.worker = self.new_worker()

    def new_worker(self):
        route = dict(session_id=pg_fixture.SESSION, clinic_id=pg_fixture.CLINIC, calendar_id=pg_fixture.CALENDAR,
                     sender=pg_fixture.BINDING["patient_sender"], phone_id=pg_fixture.BINDING["phone_id"])
        return SessionCoordinator(store=self.store, session_id=pg_fixture.SESSION, binding=route,
            app_secret=_SECRET, digest_key=pg_fixture.KEY, transport=self.meta, calendar=self.calendar,
            clock=self.clock, image_authority=self.image_authority)

    def enqueue(self, *, text=None, kind=None, action=None):
        message = dict(id="wamid.synthetic-v8pg-input-" + str(len(self.inputs) + 1),
            timestamp=str(int(self.clock().timestamp())), **{"from": pg_fixture.BINDING["patient_sender"]})
        if text is not None:
            message.update(type="text", text={"body": text})
        else:
            prompts = [m for m in self.store.list_messages(pg_fixture.SESSION, with_presentation=True)
                       if m["message_key"].startswith(kind + ":") and m["state"] == "ACCEPTED"]
            self.assertEqual(len(prompts), 1)
            prompt = prompts[0]
            selected = next(a for a in prompt["actions"] if a["action"] == action)
            message.update(type="interactive", context={"id": prompt["provider_id"]},
                interactive={"type": "button_reply", "button_reply": {"id": selected["token"], "title": "Synthetic fixture"}})
        raw = json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp", "metadata": {"phone_number_id": pg_fixture.BINDING["phone_id"]},
            "messages": [message]}}]}]}).encode()
        signature = "sha256=" + hmac.new(_SECRET, raw, hashlib.sha256).hexdigest()
        event = inspect_incoming(raw, signature, app_secret=_SECRET, digest_key=pg_fixture.KEY, clinic_id=pg_fixture.CLINIC,
            phone_id=pg_fixture.BINDING["phone_id"], sender=pg_fixture.BINDING["patient_sender"], now=self.clock())
        record = dict(raw=raw, signature=signature, event_digest=event["event_digest"])
        self.assertEqual(self.store.enqueue_raw(pg_fixture.SESSION, **record)["status"], "ENQUEUED")
        self.inputs.append(record)
        return record

    def patient_confirmed(self):
        self.enqueue(text="continuar")
        self.assertEqual(self.worker.tick(), "OFFERED")
        self.assertEqual(self.meta.calls, ["resume", "offer"])
        self.worker = self.new_worker()
        self.assertEqual(self.worker.tick(), "OFFERED")
        self.assertEqual(self.meta.calls, ["resume", "offer"])
        self.enqueue(kind="offer", action="SELECT")
        self.assertEqual(self.worker.tick(), "SELECTED")
        self.assertFalse(self.calendar.calls)
        self.enqueue(kind="patient_review", action="CONFIRM")
        self.assertEqual(self.worker.tick(), "AWAITING_PROFESSIONAL")
        self.assertFalse(self.calendar.calls)
        before = list(self.meta.calls)
        self.worker = self.new_worker()
        self.assertEqual(self.worker.tick(), "AWAITING_PROFESSIONAL")
        self.assertEqual(self.meta.calls, before)

    def test_signed_three_event_booking_uses_real_claim_and_restart_never_resends(self):
        self.patient_confirmed()
        self.enqueue(kind="professional_review", action="APPROVE")
        self.assertEqual(self.worker.tick(), "BOOKED")
        self.assertEqual(self.calendar.authorizations, [False, True])
        self.assertEqual(len(self.calendar.calls), 1)
        booked = self.store.snapshot(pg_fixture.SESSION)
        self.assertEqual(booked["state"]["booking"]["status"], "CONFIRMED")
        self.assertEqual(booked["state"]["booking"]["event_id"], "synthetic-v8pg-calendar-event")
        self.assertEqual(len({booked["state"][k] for k in (
            "selection_event_digest", "confirmation_event_digest", "professional_event_digest")}), 3)
        messages = self.store.list_messages(pg_fixture.SESSION, with_presentation=True)
        self.assertEqual(len(messages), 6)
        self.assertTrue(all(m["state"] == "ACCEPTED" and m["provider_id"] and m["attempted_at"] for m in messages))
        before = list(self.meta.calls)
        self.assertEqual(self.store.enqueue_raw(pg_fixture.SESSION, **self.inputs[-1])["status"], "ALREADY_ENQUEUED")
        self.worker = self.new_worker()
        self.assertEqual(self.worker.tick(), "BOOKED")
        self.assertEqual(self.meta.calls, before)
        self.assertEqual(len(self.calendar.calls), 1)
        self.assertEqual(self.db.sql("SELECT count(*) FROM nexus_v6_test.bookings"), [(0,)])
        self.assertEqual(self.db.sql("SELECT count(*) FROM nexus_v7_test.v8_session_booking_claims WHERE session_id=%s",
                                    (pg_fixture.SESSION,)), [(1,)])

    def test_missing_real_claim_and_altered_professional_proof_deny_admission(self):
        self.calendar.defer = True
        self.patient_confirmed()
        self.enqueue(kind="professional_review", action="APPROVE")
        self.assertEqual(self.worker.tick(), "ACCESS_RENEWAL_REQUIRED")
        approved = self.store.snapshot(pg_fixture.SESSION)
        self.assertEqual(approved["phase"], "APPROVED")
        self.assertTrue(verify_booking_evidence(self.store, approved, app_secret=_SECRET,
                                               digest_key=pg_fixture.KEY, now=self.clock()))
        self.assertFalse(self.calendar.authorize(approved))
        claimed = self.calendar.claim(approved)
        self.assertTrue(self.calendar.authorize(claimed))
        changed = deepcopy(claimed)
        changed["state"]["professional_event_digest"] = "0" * 64
        self.assertFalse(self.calendar.authorize(changed))
        # Corrupt only this guarded disposable fixture's mutable session JSON.
        # Immutable raw inbox bytes, accepted receipts and claim proof remain
        # untouched, so both cryptographic evidence and the real claim deny it.
        self.db.sql("UPDATE nexus_v7_test.v8_session_sessions SET state_json="
            "jsonb_set(state_json,'{professional_event_digest}',to_jsonb(%s::text)) WHERE session_id=%s",
            ("0" * 64, pg_fixture.SESSION))
        corrupted = self.store.snapshot(pg_fixture.SESSION)
        self.assertFalse(verify_booking_evidence(self.store, corrupted, app_secret=_SECRET,
                                                digest_key=pg_fixture.KEY, now=self.clock()))
        self.assertFalse(self.calendar.authorize(corrupted))
        self.assertEqual(self.db.sql("SELECT status FROM nexus_v7_test.v8_session_booking_claims WHERE session_id=%s",
                                    (pg_fixture.SESSION,)), [("CLAIMED",)])
        self.assertNotIn("confirmed", self.meta.calls)
        self.assertEqual(self.db.sql("SELECT count(*) FROM nexus_v6_test.bookings"), [(0,)])

    def test_image_plans_survive_restart_and_historical_three_role_evidence(self):
        self.image_authority = _ImagePort(self)
        initial = self.store.snapshot(pg_fixture.SESSION)
        planned = build_message(initial, "resume", pg_fixture.KEY,
            pg_fixture.BINDING["patient_sender"], presentation=self.image_authority.descriptor)
        persisted = self.store.plan_message(pg_fixture.SESSION, **planned,
                                            expected_revision=initial["revision"])
        self.assertEqual(persisted["status"], "PLANNED")
        self.assertEqual(resolve_presentation(persisted["message"], session_id=pg_fixture.SESSION,
                                              digest_key=pg_fixture.KEY), self.image_authority.descriptor)
        self.worker = self.new_worker()
        self.patient_confirmed()
        self.enqueue(kind="professional_review", action="APPROVE")
        self.assertEqual(self.worker.tick(), "BOOKED")
        self.assertEqual(self.calendar.authorizations, [False, True])
        messages = self.store.list_messages(pg_fixture.SESSION, with_presentation=True)
        self.assertEqual(len(messages), 6)
        self.assertEqual(self.image_authority.calls, 5,
                         "The preexisting PLANNED resume and every ACCEPTED prompt must be reused")
        for receipt in messages:
            self.assertEqual(receipt["state"], "ACCEPTED")
            self.assertEqual(resolve_presentation(receipt, session_id=pg_fixture.SESSION,
                                                  digest_key=pg_fixture.KEY), self.image_authority.descriptor)
            payload = receipt["payload"]
            image = payload["image"] if payload["type"] == "image" else payload["interactive"]["header"]["image"]
            self.assertEqual(image["id"], self.image_authority.descriptor["media_id"])
        self.assertEqual(self.db.sql("SELECT count(*) FROM nexus_v7_test.v8_session_events "
            "WHERE session_id=%s AND event_kind='MESSAGE_PRESENTATION'", (pg_fixture.SESSION,)), [(6,)])

        # The snapshot at actual admission is only an input to historical proof
        # verification here. The live session stays BOOKED; no new admission,
        # mutable clock, epoch or provider operation is requested.
        approved = self.calendar.calls[0]
        historical_at = datetime.fromisoformat(self.image_authority.descriptor["expires_at"]) + timedelta(seconds=1)
        self.assertLess(historical_at, datetime.fromisoformat(approved["state"]["professional_expires_at"]))
        self.assertTrue(verify_booking_evidence(self.store, approved, app_secret=_SECRET,
                                               digest_key=pg_fixture.KEY, now=historical_at),
                        "Media expiry must not erase the three already signed role events")
        for kind, phase in (("offer", "OFFERED"), ("patient_review", "SELECTED"),
                            ("professional_review", "AWAITING_PROFESSIONAL")):
            prior = deepcopy(approved)
            prior["phase"] = phase
            semantic = build_message(prior, kind, pg_fixture.KEY, pg_fixture.BINDING["patient_sender"])
            receipt = next(m for m in messages if m["message_key"] == semantic["message_key"])
            self.assertEqual(receipt["actions"], semantic["actions"],
                             "Adding presentation must not change role, choice, deadline or token")

        self.image_authority.available = False
        before = list(self.meta.calls)
        self.assertEqual(self.store.enqueue_raw(pg_fixture.SESSION, **self.inputs[-1])["status"], "ALREADY_ENQUEUED")
        self.worker = self.new_worker()
        self.assertEqual(self.worker.tick(), "BOOKED")
        self.assertEqual(self.meta.calls, before)
        self.assertEqual(self.image_authority.calls, 5)
        self.assertEqual(len(self.calendar.calls), 1)

        # Corrupt only the guarded disposable outbox. The immutable seal stays
        # intact, so a substituted media ID cannot pass as an accepted prompt.
        review = next(m for m in messages if m["message_key"].startswith("professional_review:"))
        self.db.sql("UPDATE nexus_v7_test.v8_session_outbox SET payload_json="
            "jsonb_set(payload_json,'{interactive,header,image,id}',to_jsonb(%s::text)) "
            "WHERE session_id=%s AND message_key=%s",
            ("999999999999999", pg_fixture.SESSION, review["message_key"]))
        self.assertFalse(verify_booking_evidence(self.store, approved, app_secret=_SECRET,
                                                digest_key=pg_fixture.KEY, now=historical_at))
        self.assertEqual(self.db.sql("SELECT count(*) FROM nexus_v6_test.bookings"), [(0,)])


if __name__ == "__main__":
    unittest.main()
