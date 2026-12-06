"""Signed-envelope and canonical-receipt tests; no provider I/O or live sends."""
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import unittest
from unittest.mock import patch

from scripts.v8_intake_protocol import (
    STAGES, action_token, build_message, initial_state, inspect_incoming,
    transition, validate_payload, validate_state, verify_reply,
)
from scripts.v8_session_image import IMAGE_SHA
from scripts.v8_session_protocol import sender_digest


UTC = timezone.utc
KEY = b"private-fresh-intake-key-32-bytes!"
SECRET = b"private-meta-signature-test-key-32"
PATIENT = "5511995814886"
PHONE = "1368227223044885"
NOW = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)


def iso(value):
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def image(expires_at=NOW + timedelta(days=20)):
    return dict(version=1, asset_sha256=IMAGE_SHA, media_id="123456789012345",
                expires_at=iso(expires_at))


def snapshot(stage="MOTIVE"):
    state = initial_state(protocol_version=2 if stage == "MODE" else 1)
    state["stage"] = stage
    if stage != "WAIT_USER":
        state["last_user_at"] = iso(NOW - timedelta(seconds=10))
    if stage in ("VISIT", "REVIEW_VISIT", "EXAMS", "REVIEW_EXAMS", "EXAM_KIND",
                 "REVIEW_EXAM_KIND", "FINAL_REVIEW", "COMPLETE"):
        state["answers"]["motive"] = "avaliacao_ficticia"
    if stage in ("EXAMS", "REVIEW_EXAMS", "EXAM_KIND", "REVIEW_EXAM_KIND", "FINAL_REVIEW", "COMPLETE"):
        state["answers"]["visit"] = "primeira_consulta"
    if stage in ("EXAM_KIND", "REVIEW_EXAM_KIND", "FINAL_REVIEW", "COMPLETE"):
        state["answers"]["exams"] = "sim"
    if stage in ("FINAL_REVIEW", "COMPLETE"):
        state["answers"]["exam_kind"] = "radiografia_ficticia"
    if stage.startswith("REVIEW_"):
        state["pending_choice"] = "1"
    if stage == "COMPLETE":
        state.update(completion_event_digest="d" * 64, confirmed_at=state["last_user_at"])
    result = dict(intake_id="v8s-solo-fresh-20261120-a", clinic_id="solo",
        calendar_id="isolated-test-calendar", patient_sender=PATIENT, professional_sender=PATIENT,
        phone_id=PHONE, sender_digest=sender_digest(digest_key=KEY, clinic_id="solo", sender=PATIENT),
        binding_hash="a" * 64, self_review_approved=True,
        created_at=iso(NOW - timedelta(hours=1)), expires_at=iso(NOW + timedelta(hours=23)),
        revision=0 if stage == "WAIT_USER" else 1, state=state)
    if stage == "MODE":
        result["protocol_version"] = 2
    return result


def plan(value=None, presentation=None):
    return build_message(value or snapshot(), digest_key=KEY, recipient=PATIENT,
                         presentation=presentation)


def receipt(value=None, *, presentation=None, sent=NOW - timedelta(seconds=2), provider_id="wamid.prompt"):
    return dict(plan(value, presentation), state="ACCEPTED", provider_id=provider_id, attempted_at=iso(sent))


def message(body="agendar", *, timestamp=NOW, provider_id="wamid.input"):
    return dict(id=provider_id, **{"from": PATIENT}, timestamp=str(int(timestamp.timestamp())),
                type="text", text=dict(body=body))


def reply(token, *, timestamp=NOW, context="wamid.prompt", provider_id="wamid.input"):
    value = message(timestamp=timestamp, provider_id=provider_id)
    del value["text"]
    value.update(type="interactive", interactive=dict(type="button_reply",
        button_reply=dict(id=token, title="This client title grants no authority")))
    if context is not None:
        value["context"] = dict(id=context)
    return value


def raw_envelope(value, *, status=False, phone=PHONE):
    return json.dumps(dict(object="whatsapp_business_account", entry=[dict(changes=[dict(
        field="messages", value=dict(messaging_product="whatsapp", metadata=dict(phone_number_id=phone),
            **{"statuses" if status else "messages": [value]}))])])).encode()


def inspect(value, *, now=NOW, bad_signature=False, phone=PHONE, status=False, raw=None):
    raw = raw if raw is not None else raw_envelope(value, status=status, phone=phone)
    signature = "sha256=" + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
    if bad_signature:
        signature = "sha256=" + "0" * 64
    return inspect_incoming(raw, signature, app_secret=SECRET, digest_key=KEY, clinic_id="solo",
                            phone_id=PHONE, sender=PATIENT, now=now)


def advance(value, choice, *, when=NOW, presentation=None):
    prompt_id = "wamid.prompt." + str(value["revision"])
    recorded = receipt(value, presentation=presentation, sent=when - timedelta(seconds=1), provider_id=prompt_id)
    action = next(a for a in recorded["actions"] if a["choice"] == choice)
    event = inspect(reply(action["token"], timestamp=when, context=prompt_id,
                          provider_id="wamid.reply." + str(value["revision"])), now=when)
    verified = verify_reply(event, recorded, value, digest_key=KEY, now=when)
    result = copy.deepcopy(value)
    result["state"] = transition(value, event, choice=verified, now=when)
    result["revision"] += 1
    return result, event, recorded


class FreshIntakeProtocolTests(unittest.TestCase):
    def test_initial_state_requires_real_signed_start_and_cannot_send(self):
        value = snapshot("WAIT_USER")
        self.assertEqual(value["state"], dict(stage="WAIT_USER", answers={}, pending_choice=None,
            last_user_at=None, completion_event_digest=None, confirmed_at=None))
        with self.assertRaises(PermissionError):
            plan(value)
        for body in ("oi", "Olá", " continuar ", "agendar", "bom dia", "boa tarde", "boa noite"):
            event = inspect(message(body))
            self.assertEqual(event["kind"], "START")
            state = transition(value, event, now=NOW)
            self.assertEqual(state["stage"], "MOTIVE")
            self.assertEqual(state["answers"], {})
            self.assertEqual(state["last_user_at"], iso(NOW))
        for body in ("Confirmar", "1", "sim", "horários", "quero qualquer coisa", "agendar agora"):
            event = inspect(message(body))
            self.assertEqual(transition(value, event, now=NOW), initial_state())
        with self.assertRaises(PermissionError):
            inspect(message(), bad_signature=True)

    def test_compound_opening_starts_only_the_questionnaire(self):
        initial = snapshot("WAIT_USER")
        for body in ("Oi, quero agendar", "Bom dia! Gostaria de marcar uma consulta."):
            with self.subTest(body=body):
                event = inspect(message(body))
                self.assertEqual(event["kind"], "START")
                state = transition(initial, event, now=NOW)
                self.assertEqual(state["stage"], "MOTIVE")
                self.assertEqual(state["answers"], {})
                pending = snapshot("REVIEW_EXAMS")
                self.assertEqual(transition(pending, event, now=NOW), pending["state"])
        for body in ("Oi, não quero agendar", "Oi, quero cancelar", "Oi, quero agendar ou cancelar"):
            with self.subTest(body=body):
                self.assertEqual(transition(initial, inspect(message(body)), now=NOW), initial["state"])

    def test_signed_happy_path_preserves_individual_reviews_and_distinct_final_event(self):
        value = snapshot("WAIT_USER")
        start = inspect(message(timestamp=NOW - timedelta(seconds=20)), now=NOW)
        value["state"] = transition(value, start, now=NOW)
        value["revision"] += 1
        previous = []
        stages = []
        choices = ("1", "CONFIRM", "1", "CONFIRM", "1", "CONFIRM", "1", "CONFIRM")
        for i, choice in enumerate(choices):
            before = copy.deepcopy(value)
            value, event, _ = advance(value, choice, when=NOW + timedelta(seconds=10*i), presentation=image())
            previous.append(event["event_digest"])
            stages.append(value["state"]["stage"])
            self.assertEqual(before["state"]["completion_event_digest"], None)
            if choice == "1":
                self.assertEqual(value["state"]["answers"], before["state"]["answers"])
        self.assertEqual(stages, ["REVIEW_MOTIVE", "VISIT", "REVIEW_VISIT", "EXAMS",
                                 "REVIEW_EXAMS", "EXAM_KIND", "REVIEW_EXAM_KIND", "FINAL_REVIEW"])
        self.assertIsNone(value["state"]["confirmed_at"])
        value, final, _ = advance(value, "CONFIRM", when=NOW + timedelta(seconds=90), presentation=image())
        self.assertEqual(value["state"]["stage"], "COMPLETE")
        self.assertEqual(value["state"]["completion_event_digest"], final["event_digest"])
        self.assertNotIn(final["event_digest"], previous)
        self.assertEqual(value["state"]["confirmed_at"], iso(final["timestamp"]))
        self.assertEqual(value["state"]["last_user_at"], value["state"]["confirmed_at"])
        self.assertEqual(value["state"]["answers"], dict(motive="avaliacao_ficticia",
            visit="primeira_consulta", exams="sim", exam_kind="radiografia_ficticia"))

    def test_no_and_unknown_exam_answers_skip_exam_kind_after_confirmation(self):
        for choice, answer in (("2", "nao"), ("3", "nao_sei")):
            with self.subTest(choice=choice):
                value, _, _ = advance(snapshot("EXAMS"), choice)
                self.assertEqual(value["state"]["stage"], "REVIEW_EXAMS")
                self.assertNotIn("exams", value["state"]["answers"])
                value, _, _ = advance(value, "CONFIRM", when=NOW + timedelta(seconds=10))
                self.assertEqual(value["state"]["stage"], "FINAL_REVIEW")
                self.assertEqual(value["state"]["answers"]["exams"], answer)
                self.assertNotIn("exam_kind", value["state"]["answers"])
                value, _, _ = advance(value, "CONFIRM", when=NOW + timedelta(seconds=20))
                self.assertEqual(value["state"]["stage"], "COMPLETE")

    def test_question_correction_discards_only_pending_choice_and_stale_capability(self):
        for stage in ("MOTIVE", "VISIT", "EXAMS", "EXAM_KIND"):
            with self.subTest(stage=stage):
                original = snapshot(stage)
                reviewed, old_event, old_receipt = advance(original, "1")
                corrected, _, _ = advance(reviewed, "CORRECT", when=NOW + timedelta(seconds=10))
                self.assertEqual(corrected["state"]["stage"], stage)
                self.assertIsNone(corrected["state"]["pending_choice"])
                self.assertEqual(corrected["state"]["answers"], original["state"]["answers"])
                with self.assertRaises(PermissionError):
                    verify_reply(old_event, old_receipt, corrected, digest_key=KEY,
                                 now=NOW + timedelta(seconds=10))
                self.assertNotEqual(plan(original)["actions"], plan(corrected)["actions"])

    def test_final_correction_requires_new_answers_and_complete_is_terminal(self):
        value, _, _ = advance(snapshot("FINAL_REVIEW"), "CORRECT")
        self.assertEqual(value["state"]["stage"], "MOTIVE")
        self.assertEqual(value["state"]["answers"], {})
        self.assertIsNone(value["state"]["completion_event_digest"])
        complete = snapshot("COMPLETE")
        self.assertEqual(transition(complete, inspect(message()), now=NOW), complete["state"])

    def test_unknown_text_audio_queries_status_and_repeated_greetings_do_not_change_prompt(self):
        value = snapshot()
        events = [inspect(message(text)) for text in ("confirmar", "1", "sim", "status", "continuar")]
        audio = message()
        del audio["text"]
        audio.update(type="audio", audio=dict(id="123456", mime_type="audio/ogg"))
        events.append(inspect(audio))
        events.append(inspect(dict(id="wamid.delivery", recipient_id=PATIENT,
            timestamp=str(int(NOW.timestamp())), status="delivered"), status=True))
        for event in events:
            with self.subTest(kind=event["kind"]):
                self.assertEqual(transition(value, event, now=NOW), value["state"])
                with self.assertRaises(PermissionError):
                    transition(value, event, choice="1", now=NOW)

    def test_all_action_messages_and_completion_have_one_original_image(self):
        for stage in STAGES - {"WAIT_USER"}:
            with self.subTest(stage=stage):
                value = snapshot(stage)
                planned = plan(value, image())
                payload = planned["payload"]
                self.assertEqual(planned["presentation"]["asset_sha256"], IMAGE_SHA)
                self.assertEqual(validate_payload(payload, snapshot=value, digest_key=KEY,
                    recipient=PATIENT, presentation=image()), payload)
                if stage == "COMPLETE":
                    self.assertEqual(payload["type"], "image")
                    self.assertEqual(payload["image"]["id"], image()["media_id"])
                    self.assertLessEqual(len(payload["image"]["caption"]), 1024)
                    self.assertIn("ainda depende", payload["image"]["caption"])
                else:
                    self.assertEqual(payload["interactive"]["header"],
                                     dict(type="image", image=dict(id=image()["media_id"])))
                    self.assertLessEqual(len(payload["interactive"]["body"]["text"]), 1024)
                self.assertLessEqual(len(json.dumps(payload).encode()), 8192)
        opening = plan()["payload"]["interactive"]["body"]["text"]
        self.assertIn("por texto", opening)
        self.assertIn("fictícias", opening)
        self.assertNotIn("por voz", opening)

    def test_render_and_transition_are_deterministic_without_mutating_inputs_or_provider_io(self):
        value = snapshot()
        original = copy.deepcopy(value)
        with patch("urllib.request.urlopen", side_effect=AssertionError("No provider I/O")):
            first = plan(value, image())
            self.assertEqual(first, plan(value, image()))
            parsed = inspect(reply(first["actions"][0]["token"]))
            recorded = receipt(value, presentation=image())
            self.assertEqual(verify_reply(parsed, recorded, value, digest_key=KEY, now=NOW), "1")
            transition(value, parsed, choice="1", now=NOW)
        self.assertEqual(value, original)

    def test_strict_payload_rejects_edits_extra_fields_recipient_and_foreign_tokens(self):
        value, canonical = snapshot(), plan(presentation=image())["payload"]
        mutations = []
        changed = copy.deepcopy(canonical); changed["to"] = "5511999999999"; mutations.append(changed)
        changed = copy.deepcopy(canonical); changed["extra"] = True; mutations.append(changed)
        changed = copy.deepcopy(canonical); changed["interactive"]["body"]["text"] += " Edit"; mutations.append(changed)
        changed = copy.deepcopy(canonical); changed["interactive"]["header"]["image"]["id"] = "999999"; mutations.append(changed)
        changed = copy.deepcopy(canonical); changed["interactive"]["action"]["buttons"][0]["reply"]["id"] = "NXS8S." + "0"*64; mutations.append(changed)
        changed = copy.deepcopy(canonical); changed["interactive"]["action"]["buttons"] = tuple(changed["interactive"]["action"]["buttons"]); mutations.append(changed)
        for changed in mutations:
            with self.assertRaises(PermissionError):
                validate_payload(changed, snapshot=value, digest_key=KEY, recipient=PATIENT, presentation=image())
        text = plan(snapshot("COMPLETE"))["payload"]
        text["text"]["preview_url"] = 0
        with self.assertRaises(PermissionError):
            validate_payload(text, snapshot=snapshot("COMPLETE"), digest_key=KEY, recipient=PATIENT)

    def test_receipt_must_match_full_canonical_actions_payload_and_accepted_state(self):
        original = receipt()
        event = inspect(reply(original["actions"][0]["token"]))
        self.assertEqual(verify_reply(event, original, snapshot(), digest_key=KEY, now=NOW), "1")
        mutations = []
        for key, value in (("state", "INTENT"), ("state", "UNKNOWN"), ("message_key", "intake:other"),
                           ("expires_at", iso(NOW + timedelta(hours=22)))):
            changed = copy.deepcopy(original); changed[key] = value; mutations.append(changed)
        changed = copy.deepcopy(original); changed["actions"][0]["choice"] = "2"; mutations.append(changed)
        changed = copy.deepcopy(original); changed["actions"].append(changed["actions"][0]); mutations.append(changed)
        changed = copy.deepcopy(original); changed["actions"][0]["extra"] = "ignored?"; mutations.append(changed)
        changed = copy.deepcopy(original); changed["payload"]["interactive"]["body"]["text"] += "!"; mutations.append(changed)
        changed = copy.deepcopy(original); changed.pop("attempted_at"); mutations.append(changed)
        for changed in mutations:
            with self.assertRaises(PermissionError):
                verify_reply(event, changed, snapshot(), digest_key=KEY, now=NOW)

    def test_context_is_required_exact_and_distinct_from_incoming_event(self):
        recorded = receipt()
        token = recorded["actions"][0]["token"]
        for context in (None, "wamid.other"):
            with self.subTest(context=context), self.assertRaises(PermissionError):
                verify_reply(inspect(reply(token, context=context)), recorded, snapshot(), digest_key=KEY, now=NOW)
        with self.assertRaises(PermissionError):
            verify_reply(inspect(reply(token, provider_id="wamid.prompt")), recorded, snapshot(), digest_key=KEY, now=NOW)

    def test_postgres_timestamp_roundtrip_only_normalizes_typed_receipt_columns(self):
        value = snapshot()
        for descriptor in (None, image()):
            recorded = receipt(value, presentation=descriptor)
            event = inspect(reply(recorded["actions"][0]["token"]))
            for expires in (NOW + timedelta(hours=23), (NOW + timedelta(hours=23)).isoformat()):
                with self.subTest(image=descriptor is not None, expires=expires):
                    roundtripped = {**recorded, "expires_at": expires,
                                    "attempted_at": NOW - timedelta(seconds=2)}
                    self.assertEqual(verify_reply(event, roundtripped, value, digest_key=KEY, now=NOW), "1")
            changed = copy.deepcopy(recorded)
            changed["actions"][0]["expires_at"] = (NOW + timedelta(hours=23)).isoformat()
            with self.assertRaises(PermissionError):
                verify_reply(event, changed, value, digest_key=KEY, now=NOW)

    def test_prompt_timestamp_microseconds_keep_exact_skew_and_now_boundaries(self):
        value = snapshot()
        recorded = receipt(value, sent=NOW + timedelta(microseconds=500000))
        token = recorded["actions"][0]["token"]
        processed = NOW + timedelta(seconds=1)
        # Meta message times have seconds while the persisted attempt has
        # microseconds. The bound skew permits this same-second genuine reply.
        event = inspect(reply(token, timestamp=NOW), now=processed)
        self.assertEqual(verify_reply(event, recorded, value, digest_key=KEY, now=processed), "1")
        with self.assertRaises(PermissionError):
            verify_reply(event, recorded, value, digest_key=KEY, now=NOW + timedelta(microseconds=499999))
        # 4.5 seconds before the receipt is within the five-second bound;
        # 5.5 seconds is outside it. Required provider context still matches.
        allowed = inspect(reply(token, timestamp=NOW - timedelta(seconds=4)), now=processed)
        denied = inspect(reply(token, timestamp=NOW - timedelta(seconds=5)), now=processed)
        self.assertEqual(verify_reply(allowed, recorded, value, digest_key=KEY, now=processed), "1")
        with self.assertRaises(PermissionError):
            verify_reply(denied, recorded, value, digest_key=KEY, now=processed)

    def test_tokens_bind_intake_revision_stage_original_binding_and_message_semantics(self):
        value, original = snapshot(), plan()
        changes = ({"intake_id": "v8s-another-fresh-intake"}, {"revision": 2},
                   {"binding_hash": "b"*64}, {"calendar_id": "other-isolated-calendar"},
                   {"expires_at": iso(NOW + timedelta(hours=22))})
        event = inspect(reply(original["actions"][0]["token"]))
        for fields in changes:
            changed = {**value, **fields}
            with self.subTest(fields=fields):
                self.assertNotEqual(plan(changed)["actions"][0]["token"], original["actions"][0]["token"])
                with self.assertRaises(PermissionError):
                    verify_reply(event, receipt(), changed, digest_key=KEY, now=NOW)
        for field, replacement in (("intake_id", "different-intake"), ("clinic_id", "another-clinic"),
            ("sender_digest", "b"*64), ("binding_hash", "b"*64), ("revision", 3),
            ("stage", "EXAMS"), ("message_key", "other:message"), ("message_digest", "c"*64),
            ("choice", "2"), ("expires_at", iso(NOW + timedelta(hours=22)))):
            with self.subTest(field=field):
                action = {**original["actions"][0], field: replacement}
                self.assertNotEqual(action_token(action, digest_key=KEY), original["actions"][0]["token"])

    def test_original_solo_identity_is_required_and_old_booked_snapshot_is_not_intake(self):
        for fields in ({"patient_sender": "5511999999999"}, {"professional_sender": "5511999999999"},
            {"phone_id": "123456"}, {"sender_digest": "0"*64}, {"self_review_approved": False},
            {"self_review_approved": 1}, {"revision": True}, {"calendar_id": "primary"},
            {"expires_at": iso(NOW + timedelta(days=2))}, {"created_at": "2026-11-20T13:00:00"}):
            with self.subTest(fields=fields), self.assertRaises(PermissionError):
                plan({**snapshot(), **fields})
        original = snapshot()
        original["session_id"] = original.pop("intake_id")
        original["phase"] = "BOOKED"
        with self.assertRaises(PermissionError):
            plan(original)
        foreign = message(); foreign["from"] = "5511999999999"
        for kwargs in ({"phone": "123456"}, {}):
            with self.assertRaises(PermissionError):
                inspect(foreign, **kwargs)

    def test_bad_signature_duplicate_fields_batch_and_foreign_token_never_authorize(self):
        token = plan()["actions"][0]["token"]
        with self.assertRaises(PermissionError):
            inspect(reply(token), bad_signature=True)
        raw = raw_envelope(reply(token))
        raw = raw.replace(b'"from": "' + PATIENT.encode() + b'"',
                          b'"from": "' + PATIENT.encode() + b'", "from": "' + PATIENT.encode() + b'"')
        with self.assertRaises(PermissionError):
            inspect(None, raw=raw)
        batch = json.loads(raw_envelope(reply(token)))
        batch["entry"][0]["changes"][0]["value"]["messages"].append(message())
        with self.assertRaises(PermissionError):
            inspect(None, raw=json.dumps(batch).encode())
        for prefix in ("NXS8S.", "NXS7.", "legacy."):
            event = inspect(reply(prefix + "a"*64))
            self.assertEqual(event["kind"], "IGNORED")
            self.assertIsNone(event["token"])

    def test_stale_future_precreation_nonmonotonic_and_pre_prompt_replies_are_rejected(self):
        value, recorded = snapshot(), receipt()
        token = recorded["actions"][0]["token"]
        for when in (NOW - timedelta(hours=2), NOW - timedelta(seconds=11),
                     NOW + timedelta(seconds=31)):
            with self.subTest(when=when), self.assertRaises(PermissionError):
                event = inspect(reply(token, timestamp=when), now=NOW)
                verify_reply(event, recorded, value, digest_key=KEY, now=NOW)
        value["state"]["last_user_at"] = iso(NOW - timedelta(minutes=1))
        event = inspect(reply(token, timestamp=NOW - timedelta(seconds=8)))
        # Rebuild this earlier prompt's capabilities, keeping the forbidden old reply time.
        recorded = receipt(value)
        event = inspect(reply(recorded["actions"][0]["token"], timestamp=NOW - timedelta(seconds=8)))
        with self.assertRaises(PermissionError):
            verify_reply(event, recorded, value, digest_key=KEY, now=NOW)
        recorded = receipt()
        event = inspect(reply(recorded["actions"][0]["token"]))
        for now in (NOW - timedelta(seconds=3), NOW + timedelta(hours=23)):
            with self.assertRaises(PermissionError):
                verify_reply(event, recorded, snapshot(), digest_key=KEY, now=now)

    def test_image_historical_verification_survives_expiry_but_every_seal_edit_fails(self):
        descriptor = image(NOW - timedelta(minutes=1))
        recorded = receipt(presentation=descriptor)
        event = inspect(reply(recorded["actions"][0]["token"]))
        self.assertEqual(verify_reply(event, recorded, snapshot(), digest_key=KEY, now=NOW), "1")
        mutations = []
        for field in ("presentation", "presentation_hmac"):
            changed = copy.deepcopy(recorded); changed.pop(field); mutations.append(changed)
        changed = copy.deepcopy(recorded); changed["presentation_hmac"] = "0"*64; mutations.append(changed)
        changed = copy.deepcopy(recorded); changed["presentation"]["media_id"] = "999999"; mutations.append(changed)
        changed = copy.deepcopy(recorded); changed["presentation"]["asset_sha256"] = "0"*64; mutations.append(changed)
        changed = copy.deepcopy(recorded); changed["payload"]["interactive"]["header"]["image"]["id"] = "999999"; mutations.append(changed)
        changed = copy.deepcopy(recorded); changed["actions"][0]["choice"] = "2"; mutations.append(changed)
        for changed in mutations:
            with self.assertRaises(PermissionError):
                verify_reply(event, changed, snapshot(), digest_key=KEY, now=NOW)

    def test_malformed_or_prefilled_states_cannot_skip_confirmation(self):
        cases = []
        changed = initial_state(); changed["answers"] = {"motive": "avaliacao_ficticia"}; cases.append(changed)
        changed = snapshot()["state"]; changed["pending_choice"] = "1"; cases.append(changed)
        changed = snapshot("REVIEW_MOTIVE")["state"]; changed["pending_choice"] = None; cases.append(changed)
        changed = snapshot("REVIEW_MOTIVE")["state"]; changed["pending_choice"] = 1; cases.append(changed)
        changed = snapshot("FINAL_REVIEW")["state"]; changed["answers"].pop("exam_kind"); cases.append(changed)
        changed = snapshot("EXAM_KIND")["state"]; changed["answers"]["exams"] = "nao"; cases.append(changed)
        changed = snapshot()["state"]; changed["completion_event_digest"] = "d"*64; cases.append(changed)
        changed = snapshot("COMPLETE")["state"]; changed["confirmed_at"] = iso(NOW); cases.append(changed)
        changed = snapshot("COMPLETE")["state"]; changed["completion_event_digest"] = None; cases.append(changed)
        changed = snapshot()["state"]; changed["copied_approval"] = True; cases.append(changed)
        for changed in cases:
            with self.subTest(state=changed), self.assertRaises(PermissionError):
                validate_state(changed)


if __name__ == "__main__":
    unittest.main()
