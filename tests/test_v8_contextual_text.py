"""Signed contextual text must never confirm an unrelated pending answer."""
from copy import deepcopy
from datetime import timedelta
import hashlib
import hmac

import pytest

from scripts.v8_intake_worker import apply_input
from scripts.v8_intake_store import _transition, _Denied
from scripts.v8_contextual_text import classify_text
from tests.test_v8_intake_mode import versioned, inspect_v2
from tests.test_v8_intake_protocol import KEY, NOW, SECRET, message, raw_envelope, plan, receipt, reply, snapshot


def test_multipatient_v1_free_text_keeps_the_pending_question_and_rejects_other_sender():
    value = snapshot("REVIEW_EXAMS")
    item = message("Prefiro manhã")
    state, label, event = consume(value, item)
    assert label == "TEXT_CONTEXT_V1"
    assert state["stage"] == value["state"]["stage"]
    assert state["answers"] == value["state"]["answers"]
    assert state["pending_choice"] == value["state"]["pending_choice"]
    assert _transition(value, state, event["event_digest"], NOW, event_kind=label)
    current = dict(value, state=state, revision=value["revision"] + 1)
    assert "manhã" in plan(current)["payload"]["interactive"]["body"]["text"]

    raw = raw_envelope(dict(item, **{"from": "15550100002"}))
    signature = "sha256=" + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
    other, label = apply_input(value, dict(raw=raw, signature=signature, event_digest=event["event_digest"]),
                               [], app_secret=SECRET, digest_key=KEY, now=NOW, contextual=True,
                               v1_context=True)
    assert other == value["state"] and label == "INPUT_REJECTED"


def consume(value, item, *, contextual=True, messages=(), bad=False, negation_v2=True,
            compound_start=True, v1_context=True):
    raw = raw_envelope(item)
    event = inspect_v2(item)
    signature = "sha256=" + ("0" * 64 if bad else hmac.new(SECRET, raw, hashlib.sha256).hexdigest())
    row = dict(raw=raw, signature=signature, event_digest=event["event_digest"])
    state, label = apply_input(value, row, messages, app_secret=SECRET, digest_key=KEY,
                               now=NOW, contextual=contextual, negation_v2=negation_v2,
                               compound_start=compound_start, v1_context=v1_context)
    return state, label, event


def test_v1_context_switch_off_keeps_v1_silent_and_v2_contextual():
    # Interruptor desligado (padrão): texto livre em V1 volta ao comportamento do #358.
    value = snapshot("REVIEW_EXAMS")
    state, label, _ = consume(value, message("Prefiro manhã"), v1_context=False)
    assert label == "INPUT_QUERY" and state == value["state"]
    v2 = versioned("REVIEW_EXAMS", mode="text")
    v2["state"]["pending_choice"] = "2"
    _, label, _ = consume(v2, message("Prefiro manhã"), v1_context=False)
    assert label == "TEXT_CONTEXT_V2"


def test_compound_opening_keeps_historical_query_replay():
    from tests.test_v8_intake_protocol import snapshot

    waiting = snapshot("WAIT_USER")
    item = message("Oi, quero agendar")
    state, label, _ = consume(waiting, item)
    assert label == "INPUT_START" and state["stage"] == "MOTIVE"
    state, label, _ = consume(waiting, item, compound_start=False)
    assert label == "INPUT_QUERY" and state == waiting["state"]


def test_morning_during_exam_confirmation_and_explicit_button_still_required():
    value = versioned("REVIEW_EXAMS", mode="text")
    value["state"]["pending_choice"] = "2"
    state, label, event = consume(value, message("Eu gosto de manhã"))
    assert label == "TEXT_CONTEXT_V2"
    assert state["stage"] == "REVIEW_EXAMS" and state["pending_choice"] == "2"
    assert state["answers"] == value["state"]["answers"]
    assert state["conversation"]["period"] == "manha"
    assert _transition(value, state, event["event_digest"], NOW, event_kind=label)
    current = dict(value, state=state, revision=value["revision"] + 1)
    prompt = plan(current)
    assert "manhã" in prompt["payload"]["interactive"]["body"]["text"]
    assert "exames" in prompt["payload"]["interactive"]["body"]["text"].lower()
    recorded = receipt(current, sent=NOW)
    action = next(a for a in recorded["actions"] if a["choice"] == "CONFIRM")
    completed, label, event = consume(current, reply(action["token"], provider_id="wamid.confirm"),
                                       messages=[recorded])
    assert label == "ACTION_CONFIRM"
    assert completed["stage"] == "FINAL_REVIEW" and completed["answers"]["exams"] == "nao"
    assert completed["conversation"]["period"] == "manha"
    assert completed["conversation"]["reply"] is None
    assert _transition(current, completed, event["event_digest"], NOW, event_kind=label)


def test_correction_ambiguity_and_unknown_question_do_not_infer_answers():
    value = versioned("REVIEW_EXAMS", mode="text")
    first, _, _ = consume(value, message("Não vou levar exames, prefiro terça de manhã"))
    current = dict(value, state=first, revision=value["revision"] + 1)
    after, _, _ = consume(current, message("Na verdade prefiro à tarde", provider_id="wamid.change"))
    assert after["conversation"]["period"] == "tarde"
    assert after["stage"] == first["stage"] and after["answers"] == first["answers"]
    for text in ("Prefiro manhã ou tarde", "Qual o endereço?", "não gosto de manhã"):
        changed = classify_text(text, previous=after["conversation"], event_digest="a" * 64)
        assert changed["period"] == "tarde"
        assert changed["reply"] != "preference"


@pytest.mark.parametrize("text", [
    "Prefiro não ir de manhã",
    "Não posso ir pela manhã",
    "Quero não ter de ir de manhã",
])
def test_rejected_period_clears_matching_preference_and_preserves_pending_review(text):
    value = versioned("REVIEW_EXAMS", mode="text")
    value["state"]["pending_choice"] = "2"
    first, _, _ = consume(value, message("Prefiro manhã"))
    current = dict(value, state=first, revision=value["revision"] + 1)

    state, label, event = consume(current, message(text, provider_id="wamid.correction"))

    assert label == "TEXT_CONTEXT_V2"
    assert state["conversation"]["period"] is None
    assert state["conversation"]["reply"] == "clarify"
    assert state["stage"] == first["stage"] and state["pending_choice"] == "2"
    assert state["answers"] == first["answers"]
    assert _transition(current, state, event["event_digest"], NOW, event_kind=label)

    after = classify_text(text, previous=dict(first["conversation"], period="tarde"),
                          event_digest="a" * 64)
    assert after["period"] == "tarde"
    assert after["reply"] == "clarify"


def test_legacy_context_event_can_still_be_reduced_with_its_original_rules():
    value = versioned("REVIEW_EXAMS", mode="text")
    item = message("Prefiro não ir de manhã")
    state, label, event = consume(value, item, negation_v2=False)
    assert label == "TEXT_CONTEXT"
    assert state["conversation"]["period"] == "manha"
    assert _transition(value, state, event["event_digest"], NOW, event_kind=label)


def test_bad_signature_legacy_replay_and_audio_preserve_old_behavior():
    value = versioned("REVIEW_EXAMS", mode="text")
    item = message("Eu gosto de manhã")
    old, label, _ = consume(value, item, contextual=False)
    # The deployed session parser recognizes morning as a QUERY; the legacy
    # intake did not act on it. Preserve its exact journal label.
    assert old == value["state"] and label == "INPUT_QUERY"
    ignored, label, _ = consume(value, message("...", provider_id="wamid.other"), contextual=False)
    assert ignored == value["state"] and label == "INPUT_IGNORED"
    rejected, label, _ = consume(value, item, bad=True)
    assert rejected == value["state"] and label == "INPUT_REJECTED"
    audio = versioned("REVIEW_EXAMS", mode="audio")
    unchanged, _, _ = consume(audio, item)
    assert unchanged == audio["state"]


def test_store_denies_context_with_answer_change_or_unrelated_evidence():
    value = versioned("REVIEW_EXAMS", mode="text")
    state, label, event = consume(value, message("Prefiro manhã"))
    tampered = deepcopy(state)
    tampered["pending_choice"] = "2"
    with pytest.raises(_Denied):
        _transition(value, tampered, event["event_digest"], NOW, event_kind=label)
    with pytest.raises(_Denied):
        _transition(value, state, "e" * 64, NOW, event_kind=label)
