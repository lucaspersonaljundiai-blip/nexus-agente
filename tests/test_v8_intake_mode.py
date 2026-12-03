"""Versioned mode choice and signed voice binding; no provider I/O."""
import base64
from copy import deepcopy
from datetime import timedelta
import hashlib
import hmac
import json
import unittest
from unittest.mock import patch

from scripts.v8_intake_protocol import (
    audio_enabled, initial_state, inspect_incoming, protocol_version, transition,
    transition_voice, validate_state, verify_reply, verify_voice_reply,
)
from tests.test_v8_intake_protocol import (
    KEY, NOW, PATIENT, PHONE, SECRET, advance, image, inspect, iso, message,
    plan, raw_envelope, receipt, reply, snapshot,
)


# Captured from the deployed V1 implementation before adding V2. These
# fingerprints include exact text, actions, tokens and image presentation seal.
V1_PLAN_SHA256 = {
    "COMPLETE": "a0d5432a5d884e13154b8433a3f2ed2db884d5e0248f3b03fcbfba54a616d214",
    "EXAMS": "a96e6c0e8049aec2f63eeffed9ab9f71e68d4a2109a91a689d046aff2b438fa8",
    "EXAM_KIND": "30da87bd5a151fedabf254d27a394273492e111b3cb548f11f6d8ab9fd1dfeaf",
    "FINAL_REVIEW": "6935c64da497e50a5bf24551379babc61e2f6633d76307f576241daf0c442811",
    "MOTIVE": "6e2ace04d848ee9c9813494eb1eebce9e54c92af62283f1c3c700c2bdf8f8b39",
    "REVIEW_EXAMS": "55b6bac30f0d31133d6ccd76a3b9f6120e71dd5095f73aaa27be130e93b645b3",
    "REVIEW_EXAM_KIND": "8bb174ae948e0a11701c6fdacdaa3e17a7f5c49365197729280ceda189832280",
    "REVIEW_MOTIVE": "20f770c4d1662fe9bef9864080376031853e32340928deae118fd1378827651e",
    "REVIEW_VISIT": "048bc4e5c381c172f5bc077617f9036826f77712503000ac2cd57c52dd3d71ee",
    "VISIT": "82d46b230f8236915a9279167fa8852e768d5a5cb6c3f1422fea2b49a8f18221",
}


def versioned(stage="MOTIVE", *, mode="audio"):
    value = snapshot(stage)
    value["protocol_version"] = 2
    value["state"].update(protocol_version=2,
        mode=None if stage in ("WAIT_USER", "MODE") else mode)
    return value


def voice(*, context="wamid.prompt", timestamp=NOW, provider_id="wamid.voice.input"):
    value = message(timestamp=timestamp, provider_id=provider_id)
    del value["text"]
    value.update(type="audio", audio=dict(id="123456789012345", mime_type="audio/ogg; codecs=opus",
        sha256=hashlib.sha256(b"synthetic-local-voice-fixture").hexdigest()))
    if context is not None:
        value["context"] = {"id": context}
    return value


def inspect_v2(value, *, now=NOW, bad_signature=False):
    raw = raw_envelope(value)
    signature = "sha256=" + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
    return inspect_incoming(raw, "sha256=" + "0" * 64 if bad_signature else signature,
        app_secret=SECRET, digest_key=KEY, clinic_id="solo", phone_id=PHONE,
        sender=PATIENT, now=now, protocol_version=2)


def voice_advance(value, choice, *, when=NOW):
    prompt_id = "wamid.prompt." + str(value["revision"])
    recorded = receipt(value, presentation=image(), provider_id=prompt_id,
        sent=when - timedelta(seconds=2))
    event = inspect_v2(voice(context=prompt_id, timestamp=when,
        provider_id="wamid.voice." + str(value["revision"])), now=when)
    verify_voice_reply(event, recorded, value, digest_key=KEY, now=when)
    result = deepcopy(value)
    result["state"] = transition_voice(value, event, choice=choice, now=when)
    result["revision"] += 1
    return result, event


class VersionedModeTests(unittest.TestCase):
    def test_v1_initial_state_and_all_rendered_receipts_remain_exact(self):
        self.assertEqual(initial_state(), {
            "stage": "WAIT_USER", "answers": {}, "pending_choice": None,
            "last_user_at": None, "completion_event_digest": None, "confirmed_at": None,
        })
        for stage, expected in V1_PLAN_SHA256.items():
            with self.subTest(stage=stage):
                encoded = json.dumps(plan(snapshot(stage), image()), sort_keys=True,
                                     separators=(",", ":"), ensure_ascii=True).encode()
                self.assertEqual(hashlib.sha256(encoded).hexdigest(), expected)

    def test_version_discriminators_and_mode_prefix_are_strict(self):
        self.assertEqual(protocol_version(initial_state()), 1)
        self.assertFalse(audio_enabled(initial_state()))
        for bad in (True, False, 0, 3, "2", None):
            with self.subTest(version=bad), self.assertRaises(ValueError):
                initial_state(bad)
        cases = []
        value = initial_state(); value["mode"] = "audio"; cases.append(value)
        value = initial_state(); value["protocol_version"] = 1; cases.append(value)
        value = initial_state(); value["stage"] = "MODE"; cases.append(value)
        value = initial_state(2); value.pop("mode"); cases.append(value)
        value = initial_state(2); value["mode"] = "text"; cases.append(value)
        value = versioned("MODE")["state"]; value["mode"] = "audio"; cases.append(value)
        for mode in (None, True, "voice", "TEXT", 1):
            cases.append(versioned(mode=mode)["state"])
        for value in cases:
            with self.subTest(state=value), self.assertRaises(PermissionError):
                validate_state(value)

    def test_new_start_requests_choice_before_any_question(self):
        value = versioned("WAIT_USER")
        with self.assertRaises(PermissionError):
            plan(value, image())
        value["state"] = transition(value, inspect(message()), now=NOW)
        value["revision"] += 1
        self.assertEqual(value["state"]["stage"], "MODE")
        self.assertIsNone(value["state"]["mode"])
        self.assertEqual(value["state"]["answers"], {})
        prompt = plan(value, image())
        self.assertEqual([(a["choice"], b["reply"]["title"]) for a, b in zip(prompt["actions"],
            prompt["payload"]["interactive"]["action"]["buttons"])],
            [("AUDIO", "Por áudio"), ("TEXT", "Por texto")])
        body = prompt["payload"]["interactive"]["body"]["text"]
        self.assertIn("Você prefere ser atendido por áudio ou por texto?", body)
        self.assertNotIn("Motivo da consulta", body)
        self.assertNotIn("será por texto", body)
        self.assertEqual(prompt["payload"]["interactive"]["header"]["image"]["id"], image()["media_id"])

    def test_both_button_choices_persist_before_motive_and_cannot_be_replayed(self):
        for choice, mode in (("AUDIO", "audio"), ("TEXT", "text")):
            with self.subTest(mode=mode):
                current = versioned("MODE")
                value, event, recorded = advance(current, choice, presentation=image())
                self.assertEqual(value["state"]["stage"], "MOTIVE")
                self.assertEqual(value["state"]["mode"], mode)
                self.assertEqual(audio_enabled(value["state"]), mode == "audio")
                self.assertEqual(value["state"]["answers"], {})
                self.assertNotIn("será por texto", plan(value)["payload"]["interactive"]["body"]["text"])
                with self.assertRaises(PermissionError):
                    verify_reply(event, recorded, value, digest_key=KEY, now=NOW)

    def test_questionnaire_and_final_correction_preserve_explicit_mode(self):
        for choice, mode in (("AUDIO", "audio"), ("TEXT", "text")):
            value, _, _ = advance(versioned("MODE"), choice)
            for index, answer in enumerate(("2", "CONFIRM", "2", "CONFIRM", "2", "CONFIRM"), 1):
                value, _, _ = advance(value, answer, when=NOW + timedelta(seconds=10 * index))
                self.assertEqual(value["state"]["mode"], mode)
            summary = plan(value)["payload"]["interactive"]["body"]["text"]
            self.assertIn("Formato: " + ("Áudio" if mode == "audio" else "Texto"), summary)
            corrected, _, _ = advance(value, "CORRECT", when=NOW + timedelta(seconds=70))
            self.assertEqual(corrected["state"]["mode"], mode)
            self.assertEqual(corrected["state"]["answers"], {})
            self.assertEqual(corrected["state"]["stage"], "MOTIVE")
            complete, event, _ = advance(value, "CONFIRM", when=NOW + timedelta(seconds=80))
            self.assertEqual(complete["state"]["mode"], mode)
            self.assertEqual(complete["state"]["completion_event_digest"], event["event_digest"])

    def test_snapshot_and_state_version_must_agree_and_tokens_are_not_interchangeable(self):
        v2 = versioned()
        for version in (None, True, 1, "2", 3):
            changed = deepcopy(v2)
            if version is None:
                changed.pop("protocol_version")
            else:
                changed["protocol_version"] = version
            with self.subTest(version=version), self.assertRaises(PermissionError):
                plan(changed)
        v1 = snapshot()
        self.assertNotEqual(plan(v1)["actions"], plan(v2)["actions"])
        old = receipt(v1, presentation=image())
        with self.assertRaises(PermissionError):
            verify_reply(inspect(reply(old["actions"][0]["token"])), old, v2, digest_key=KEY, now=NOW)

    def test_mode_accepts_a_verified_voice_choice_but_not_an_unsolicited_note(self):
        value = versioned("MODE")
        event = inspect_v2(voice())
        self.assertEqual(transition(value, event, now=NOW), value["state"])
        recorded = receipt(value, presentation=image())
        verify_voice_reply(event, recorded, value, digest_key=KEY, now=NOW)
        for choice, mode in (("AUDIO", "audio"), ("TEXT", "text")):
            state = transition_voice(value, event, choice=choice, now=NOW)
            self.assertEqual((state["stage"],state["mode"]),("MOTIVE",mode))
            self.assertEqual(state["answers"],{})
        for text in ("Por áudio", "Por texto"):
            event = inspect(message(text))
            self.assertEqual(transition(value, event, now=NOW), value["state"])
            with self.assertRaises(PermissionError):
                transition_voice(value, event, choice="AUDIO", now=NOW)


class SignedVoiceTests(unittest.TestCase):
    def test_v1_audio_classification_is_unchanged_and_v2_only_returns_metadata(self):
        original, new = inspect(voice()), inspect_v2(voice())
        self.assertEqual(original["kind"], "IGNORED")
        self.assertNotIn("media_id", original)
        self.assertEqual(new["kind"], "VOICE")
        self.assertEqual(new["event_digest"], original["event_digest"])
        self.assertIsNone(new["token"])
        self.assertNotIn("choice", new)
        self.assertEqual(new["media_id"], voice()["audio"]["id"])
        with self.assertRaises(PermissionError):
            inspect_v2(voice(), bad_signature=True)

    def test_voice_metadata_rejects_malformed_or_ambiguous_signed_messages(self):
        for field, value in (("id", 123456), ("id", "https://elsewhere"), ("sha256", "bad"),
            ("sha256", True), ("mime_type", "audio/mp3"), ("mime_type", None)):
            changed = voice(); changed["audio"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(PermissionError):
                inspect_v2(changed)
        changed = voice(); changed["text"] = {"body": "confirmar"}
        with self.assertRaises(PermissionError):
            inspect_v2(changed)
        changed = voice(); changed["audio"]["sha256"] = base64.b64encode(bytes.fromhex(
            changed["audio"]["sha256"])).decode()
        self.assertEqual(inspect_v2(changed)["media_sha256"], changed["audio"]["sha256"])

    def test_exact_context_binds_voice_to_current_prompt_and_retains_original_event(self):
        value, event = versioned(), inspect_v2(voice())
        recorded = receipt(value, presentation=image())
        descriptor = verify_voice_reply(event, recorded, value, digest_key=KEY, now=NOW)
        self.assertEqual(descriptor["prompt_key"], recorded["message_key"])
        self.assertEqual(descriptor["prompt_id"], recorded["provider_id"])
        self.assertEqual(descriptor["event_digest"], event["event_digest"])
        self.assertEqual(descriptor["revision"], value["revision"])
        self.assertEqual(event["kind"], "VOICE")
        self.assertIsNone(event["token"])
        self.assertEqual(transition(value, event, now=NOW), value["state"])
        with self.assertRaises(PermissionError):
            transition(value, event, choice="1", now=NOW)

    def test_unquoted_voice_requires_prior_authenticated_delivery_timestamp(self):
        value, event = versioned(), inspect_v2(voice(context=None))
        recorded = receipt(value, presentation=image(), sent=NOW - timedelta(seconds=3))
        for delivered in (None, NOW + timedelta(seconds=1), NOW - timedelta(seconds=4)):
            with self.subTest(delivered=delivered), self.assertRaises(PermissionError):
                verify_voice_reply(event, recorded, value, digest_key=KEY, now=NOW, delivered_at=delivered)
        descriptor = verify_voice_reply(event, recorded, value, digest_key=KEY, now=NOW,
            delivered_at=NOW - timedelta(seconds=2))
        self.assertEqual(descriptor["stage"], "MOTIVE")

    def test_wrong_context_is_never_repaired_by_delivery_evidence(self):
        value = versioned()
        for context in ("wamid.old", "wamid.voice.input"):
            with self.subTest(context=context), self.assertRaises(PermissionError):
                verify_voice_reply(inspect_v2(voice(context=context)), receipt(value, presentation=image()),
                    value, digest_key=KEY, now=NOW, delivered_at=NOW - timedelta(seconds=1))

    def test_edited_stale_or_uncertain_receipts_cannot_bind_voice(self):
        value, event = versioned(), inspect_v2(voice())
        original = receipt(value, presentation=image())
        mutations = []
        for field, replacement in (("state", "ATTEMPTED"), ("state", "UNKNOWN"),
            ("provider_id", "wamid.voice.input"), ("message_key", "wrong:prompt"),
            ("attempted_at", iso(NOW + timedelta(seconds=1)))):
            changed = deepcopy(original); changed[field] = replacement; mutations.append(changed)
        changed = deepcopy(original); changed["payload"]["interactive"]["body"]["text"] += "!"; mutations.append(changed)
        changed = deepcopy(original); changed["presentation_hmac"] = "0" * 64; mutations.append(changed)
        for changed in mutations:
            with self.subTest(receipt=changed["state"]), self.assertRaises(PermissionError):
                verify_voice_reply(event, changed, value, digest_key=KEY, now=NOW)
        changed = deepcopy(value); changed["revision"] += 1
        with self.assertRaises(PermissionError):
            verify_voice_reply(event, original, changed, digest_key=KEY, now=NOW)

    def test_no_voice_interpretation_before_optin_or_outside_the_questionnaire(self):
        event = inspect_v2(voice())
        for value in (snapshot(), versioned(mode="text"), versioned("COMPLETE")):
            with self.subTest(stage=value["state"]["stage"]):
                with self.assertRaises(PermissionError):
                    verify_voice_reply(event, receipt(value, presentation=image()), value, digest_key=KEY, now=NOW)
                with self.assertRaises(PermissionError):
                    transition_voice(value, event, choice="1", now=NOW)

    def test_provider_second_precision_and_deadlines_are_enforced(self):
        value = versioned()
        recorded = receipt(value, presentation=image(), sent=NOW + timedelta(microseconds=500000))
        processed = NOW + timedelta(seconds=1)
        same_second = inspect_v2(voice(timestamp=NOW), now=processed)
        self.assertTrue(verify_voice_reply(same_second, recorded, value, digest_key=KEY, now=processed))
        earlier = inspect_v2(voice(timestamp=NOW - timedelta(seconds=1)), now=processed)
        with self.assertRaises(PermissionError):
            verify_voice_reply(earlier, recorded, value, digest_key=KEY, now=processed)
        for now in (NOW, NOW + timedelta(hours=23)):
            with self.assertRaises(PermissionError):
                verify_voice_reply(same_second, recorded, value, digest_key=KEY, now=now)

    def test_voice_path_keeps_separate_answer_reviews_and_final_signed_confirmation(self):
        value, _, _ = advance(versioned("MODE"), "AUDIO")
        prior = []
        choices = ("1", "CONFIRM", "1", "CONFIRM", "1", "CONFIRM", "1", "CONFIRM", "CONFIRM")
        for index, choice in enumerate(choices, 1):
            before = deepcopy(value)
            value, event = voice_advance(value, choice, when=NOW + timedelta(seconds=10 * index))
            self.assertEqual(event["kind"], "VOICE")
            self.assertEqual(value["state"]["mode"], "audio")
            self.assertNotIn("booking", value["state"])
            if choice == "1":
                self.assertEqual(value["state"]["answers"], before["state"]["answers"])
            if index < len(choices):
                prior.append(event["event_digest"])
                self.assertIsNone(value["state"]["completion_event_digest"])
        self.assertEqual(value["state"]["stage"], "COMPLETE")
        self.assertEqual(value["state"]["completion_event_digest"], event["event_digest"])
        self.assertNotIn(event["event_digest"], prior)
        self.assertEqual(value["state"]["confirmed_at"], iso(event["timestamp"]))

    def test_voice_correction_discards_pending_answer_and_rejects_illegal_choices(self):
        value, _ = voice_advance(versioned(), "2")
        corrected, _ = voice_advance(value, "CORRECT", when=NOW + timedelta(seconds=10))
        self.assertEqual(corrected["state"]["stage"], "MOTIVE")
        self.assertEqual(corrected["state"]["answers"], {})
        self.assertIsNone(corrected["state"]["pending_choice"])
        self.assertEqual(corrected["state"]["mode"], "audio")
        for choice in (True, "CONFIRM", "AUDIO", "4", None):
            with self.subTest(choice=choice), self.assertRaises(PermissionError):
                transition_voice(versioned(), inspect_v2(voice()), choice=choice, now=NOW)

    def test_pure_helpers_do_not_mutate_inputs_or_contact_providers(self):
        value, event = versioned(), inspect_v2(voice())
        recorded = receipt(value, presentation=image())
        originals = deepcopy((value, event, recorded))
        with patch("urllib.request.urlopen", side_effect=AssertionError("No provider I/O")):
            verify_voice_reply(event, recorded, value, digest_key=KEY, now=NOW)
            transition_voice(value, event, choice="1", now=NOW)
            self.assertEqual(plan(value, image()), plan(value, image()))
        self.assertEqual((value, event, recorded), originals)


if __name__ == "__main__":
    unittest.main()
