"""Signature and canonical-receipt fixtures only; no real provider/database."""
from contextlib import contextmanager
import copy
from datetime import timedelta
import hashlib
import hmac
import json
import unittest

from scripts.v8_session_evidence import verify_booking_evidence
from scripts.v8_session_protocol import build_message, inspect_incoming, sender_digest
from scripts.v8_session_flow import _SOLO_PATIENT as RECIPIENT
from scripts.v8_session_presentation import presentation_event_ref, seal_presentation
from tests.test_v8_session_protocol import KEY, SECRET, PHONE, NOW, snapshot, interactive_event, envelope
from tests.test_v8_session_presentation import PRESENTATION


def signed(event):
    raw = json.dumps(envelope(event)).encode()
    return raw, "sha256=" + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()


class EvidenceStore:
    def __init__(self, session_id):
        self.session_id, self.inbox, self.messages, self.reads = session_id, {}, {}, []
        self.presentations = {}
        self.duplicate = False

    @contextmanager
    def owner_transaction(self):
        yield self

    def execute(self, sql, params):
        if not sql.startswith("SELECT ") or params[0] != self.session_id or len(params[1]) != 3:
            raise AssertionError("Bounded read-only evidence query required")
        self.reads.append(sql)
        if "v8_session_inbox" in sql:
            self.rows = [(key, *self.inbox[key]) for key in params[1] if key in self.inbox]
        elif "v8_session_outbox" in sql:
            names = ("message_key", "session_revision", "generation", "phase", "payload", "actions",
                     "expires_at", "state", "provider_id", "attempted_at")
            self.rows = [tuple(self.messages[key][name] for name in names) for key in params[1] if key in self.messages]
        elif "v8_session_events" in sql:
            self.rows = [(ref, 'MESSAGE_PRESENTATION', self.presentations[ref])
                         for ref in params[1] if ref in self.presentations]
        else:
            raise AssertionError("Unexpected evidence table")
        if self.duplicate and self.rows:
            self.rows[-1] = self.rows[0]

    def fetchall(self):
        return self.rows


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.session = snapshot("OFFERED")
        self.session.update(patient_sender=RECIPIENT, professional_sender=RECIPIENT, phone_id=PHONE,
                            professional_id="professional-ci", unit_id="unit-ci")
        self.session["sender_digest"] = sender_digest(digest_key=KEY, clinic_id=self.session["clinic_id"], sender=RECIPIENT)
        for option in self.session["state"]["options"]:
            from datetime import datetime
            start = datetime.fromisoformat(option["start"].replace("Z", "+00:00"))
            option["end"] = (start + timedelta(minutes=30)).isoformat()
        state = self.session["state"]
        state.update(selected_slot=None, selection_event_digest=None, confirmation_event_digest=None,
                     professional_event_digest=None, professional_decision=None, booking=None)
        self.store = EvidenceStore(self.session["session_id"])
        self.now = NOW + timedelta(minutes=20)
        self.events, self.ids, self.keys = [], [], []
        for index, (kind, phase, action, field, delay) in enumerate((
                ("offer", "OFFERED", "SELECT", "selection_event_digest", 10),
                ("patient_review", "SELECTED", "CONFIRM", "confirmation_event_digest", 60),
                ("professional_review", "AWAITING_PROFESSIONAL", "APPROVE", "professional_event_digest", 900))):
            self.session["phase"] = phase
            plan = build_message(self.session, kind, KEY, RECIPIENT)
            choice = next(a for a in plan["actions"] if a["action"] == action and a["choice"] == "slot-0")
            provider = "wamid.prompt" + str(index)
            sent = NOW + timedelta(seconds=(-60, 20, 80)[index])
            message = dict(**copy.deepcopy(plan), state="ACCEPTED", provider_id=provider, attempted_at=sent.isoformat(),
                generation=self.session["generation"], phase=phase, session_revision=7 + index)
            self.store.messages[plan["message_key"]] = message
            event = interactive_event(choice["token"], timestamp=NOW + timedelta(seconds=delay),
                                      context=provider, provider_id="wamid.action" + str(index))
            event["from"] = RECIPIENT
            raw, signature = signed(event)
            parsed = inspect_incoming(raw, signature, app_secret=SECRET, digest_key=KEY, clinic_id=self.session["clinic_id"],
                phone_id=PHONE, sender=RECIPIENT, now=self.now)
            self.store.inbox[parsed["event_digest"]] = (raw, signature)
            self.events.append(event)
            self.ids.append(parsed["event_digest"])
            self.keys.append(plan["message_key"])
            state[field] = parsed["event_digest"]
            state["selected_slot"] = "slot-0"
        state["professional_decision"] = "APPROVE"
        self.session.update(phase="BOOKING", revision=12)
        state["booking"] = dict(status="CLAIMED", run_id="nia-v6-v7-epoch-" + "a" * 24,
            operation_ref="v8book-ci", event_id=None, verified_at=None)

    def verify(self):
        return verify_booking_evidence(self.store, self.session, app_secret=SECRET, digest_key=KEY, now=self.now)

    def replace_event(self, index, **changes):
        event = copy.deepcopy(self.events[index])
        event.update(changes)
        self.store.inbox[self.ids[index]] = signed(event)

    def test_real_signatures_and_canonical_accepted_prompts_validate_after_offer_expiry(self):
        self.assertTrue(self.verify())
        self.assertEqual(len(self.store.reads), 3)
        self.assertTrue(all(sql.startswith("SELECT ") for sql in self.store.reads))

    def media_receipt(self, index):
        """Owner-sealed historical variant; keep the existing signed choices."""
        receipt = self.store.messages[self.keys[index]]
        descriptor = {**PRESENTATION, 'expires_at': '2006-01-01T00:00:00.000000Z'}
        receipt['payload']['interactive']['header'] = {
            'type': 'image', 'image': {'id': descriptor['media_id']}}
        planned = {**receipt, 'presentation': descriptor}
        self.store.presentations[presentation_event_ref(receipt['message_key'])] = dict(
            message_key=receipt['message_key'], presentation=descriptor,
            presentation_hmac=seal_presentation(self.session['session_id'], planned, digest_key=KEY))

    def test_mixed_legacy_and_image_receipts_preserve_all_three_real_signed_proofs(self):
        self.media_receipt(0)
        self.media_receipt(2)
        self.assertTrue(self.verify())
        self.assertEqual(len(self.store.reads), 3)
        self.assertEqual(len(self.store.presentations), 2)

    def test_image_receipt_requires_immutable_matching_seal_and_canonical_payload(self):
        for change in ('missing', 'seal', 'media_id', 'caption', 'descriptor', 'event_key'):
            with self.subTest(change=change):
                self.setUp(); self.media_receipt(2)
                key = self.keys[2]
                event = self.store.presentations[presentation_event_ref(key)]
                if change == 'missing': self.store.presentations.clear()
                elif change == 'seal': event['presentation_hmac'] = '0' * 64
                elif change == 'media_id': self.store.messages[key]['payload']['interactive']['header']['image']['id'] = '9988776655'
                elif change == 'caption': self.store.messages[key]['payload']['interactive']['body']['text'] += ' altered'
                elif change == 'descriptor': event['presentation']['media_id'] = '9988776655'
                elif change == 'event_key': event['message_key'] = self.keys[0]
                self.assertFalse(self.verify())

    def test_current_professional_deadline_and_explicit_test_role_are_required(self):
        for mutate in (lambda s: s.update(self_review_approved=False),
                       lambda s: s.update(professional_sender="5511888888888"),
                       lambda s: s.update(phase="AWAITING_PROFESSIONAL"),
                       lambda s: s["state"].update(professional_expires_at=self.now.isoformat()),
                       lambda s: s["state"].update(professional_decision="CHANGE")):
            self.setUp()
            mutate(self.session)
            self.assertFalse(self.verify())
            self.assertFalse(self.store.reads)

    def test_all_three_exact_unique_inbox_events_are_required(self):
        self.store.inbox.pop(self.ids[1])
        self.assertFalse(self.verify())
        self.setUp()
        self.store.duplicate = True
        self.assertFalse(self.verify())
        self.setUp()
        self.session["state"]["professional_event_digest"] = self.ids[0]
        self.assertFalse(self.verify())

    def test_bad_signature_or_altered_raw_fails_without_exposing_exception(self):
        raw, sig = self.store.inbox[self.ids[2]]
        self.store.inbox[self.ids[2]] = (raw, "sha256=" + "0" * 64)
        self.assertFalse(self.verify())
        self.store.inbox[self.ids[2]] = (raw + b" ", sig)
        self.assertFalse(self.verify())

    def test_signed_event_with_foreign_identity_or_digest_is_not_same_proof(self):
        for changes in ({"id": "wamid.another"}, {"from": "5511888888888"}):
            self.setUp()
            self.replace_event(1, **changes)
            self.assertFalse(self.verify())

    def test_professional_event_cannot_reuse_patient_token_or_plain_yes(self):
        event = copy.deepcopy(self.events[2])
        event["interactive"]["button_reply"]["id"] = self.events[1]["interactive"]["button_reply"]["id"]
        self.store.inbox[self.ids[2]] = signed(event)
        self.assertFalse(self.verify())
        event.pop("interactive")
        event.update(type="text", text={"body": "sim"})
        self.store.inbox[self.ids[2]] = signed(event)
        self.assertFalse(self.verify())

    def test_receipt_must_be_accepted_with_real_provider_id_and_attempt_time(self):
        for changed in ({"state": "PLANNED"}, {"state": "ATTEMPTED"}, {"state": "UNKNOWN"},
                        {"provider_id": None}, {"attempted_at": None}):
            self.setUp()
            self.store.messages[self.keys[1]].update(changed)
            self.assertFalse(self.verify())

    def test_outbox_payload_actions_generation_and_phase_match_canonical_plan(self):
        for case in ("payload", "actions", "generation", "phase", "revision"):
            self.setUp()
            message = self.store.messages[self.keys[2]]
            if case == "payload": message["payload"]["interactive"]["body"]["text"] += " edit"
            if case == "actions": message["actions"][0]["choice"] = "slot-1"
            if case == "generation": message["generation"] += 1
            if case == "phase": message["phase"] = "SELECTED"
            if case == "revision": message["session_revision"] = 1000
            self.assertFalse(self.verify())

    def test_changes_to_binding_answers_slot_or_generation_invalidate_prior_prompts(self):
        for mutate in (lambda s: s.update(binding_hash="b" * 64),
                       lambda s: s["answers"].update(motive="limpeza_ficticia"),
                       lambda s: s["state"].update(selected_slot="slot-1"),
                       lambda s: s.update(generation=s["generation"] + 1)):
            self.setUp()
            mutate(self.session)
            self.assertFalse(self.verify())

    def test_bookkeeping_revision_and_status_do_not_change_proof(self):
        self.session["revision"] += 3
        self.session["state"].update(last_user_at=self.now.isoformat(), status_event_digest="f" * 64)
        self.assertTrue(self.verify())

    def test_event_in_future_even_with_protocol_skew_is_denied(self):
        self.now = NOW + timedelta(seconds=890)
        self.assertFalse(self.verify())

    def test_timestamp_order_and_prompt_causality_are_required(self):
        self.store.messages[self.keys[1]]["attempted_at"] = NOW.isoformat()
        self.replace_event(1, timestamp=str(int((NOW + timedelta(seconds=5)).timestamp())))
        self.assertFalse(self.verify())
        self.setUp()
        self.store.messages[self.keys[1]]["attempted_at"] = (NOW + timedelta(minutes=3)).isoformat()
        self.assertFalse(self.verify())

    def test_distinct_events_in_same_second_are_allowed(self):
        stamp = NOW + timedelta(seconds=10)
        for index in range(3):
            self.store.messages[self.keys[index]]["attempted_at"] = stamp.isoformat()
            self.replace_event(index, timestamp=str(int(stamp.timestamp())))
        self.assertTrue(self.verify())

    def test_actual_microsecond_receipt_and_same_second_meta_event_are_allowed(self):
        stamp = NOW + timedelta(seconds=10)
        original_receipts = []
        for index in range(3):
            sent = (stamp + timedelta(microseconds=500000 + index * 100000)).isoformat()
            self.store.messages[self.keys[index]]["attempted_at"] = sent
            original_receipts.append(sent)
            self.replace_event(index, timestamp=str(int(stamp.timestamp())))
        self.assertTrue(self.verify())
        self.assertEqual([self.store.messages[k]["attempted_at"] for k in self.keys], original_receipts)

    def test_only_original_five_second_prompt_skew_is_allowed(self):
        stamp = NOW + timedelta(seconds=10)
        for index in range(3):
            self.store.messages[self.keys[index]]["attempted_at"] = (stamp + timedelta(seconds=5)).isoformat()
            self.replace_event(index, timestamp=str(int(stamp.timestamp())))
        self.assertTrue(self.verify())
        self.store.messages[self.keys[1]]["attempted_at"] = (stamp + timedelta(seconds=5, microseconds=1)).isoformat()
        self.assertFalse(self.verify())

    def test_confirmation_at_offer_deadline_is_invalid_even_with_current_professional_approval(self):
        self.replace_event(1, timestamp=str(int((NOW + timedelta(minutes=5)).timestamp())))
        self.store.messages[self.keys[2]]["attempted_at"] = (NOW + timedelta(minutes=5, seconds=1)).isoformat()
        self.assertFalse(self.verify())

    def test_foreign_context_rejected_but_omitted_context_uses_persisted_receipt(self):
        self.replace_event(2, context={"id": "wamid.foreign"})
        self.assertFalse(self.verify())
        event = copy.deepcopy(self.events[2])
        event.pop("context")
        self.store.inbox[self.ids[2]] = signed(event)
        self.assertTrue(self.verify())

    def test_reused_prompt_receipt_id_is_not_three_distinct_prompts(self):
        self.store.messages[self.keys[2]]["provider_id"] = self.store.messages[self.keys[1]]["provider_id"]
        self.assertFalse(self.verify())

    def test_database_failure_and_missing_snapshot_fail_closed(self):
        self.store.owner_transaction = lambda: (_ for _ in ()).throw(OSError("private database detail"))
        self.assertFalse(self.verify())
        self.assertFalse(verify_booking_evidence(self.store, None, app_secret=SECRET, digest_key=KEY, now=self.now))


if __name__ == "__main__":
    unittest.main()
