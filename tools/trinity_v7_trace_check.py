"""Optional OFFLINE review of sanitized V7 sequence receipts.

Does not contact providers, prove message delivery, or approve M0/G01-G10.
Not a pre-run gate. Never prints evidence content or personal identifiers.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re

MAX_BYTES = 256 * 1024
MAX_EVENTS = 128
SHA = re.compile(r"[0-9a-fA-F]{40}\Z")
STAGES = (
    "inbound", "presentation_image", "presentation_text", "presentation_audio",
    "motive_text", "motive_audio", "motive_answer",
    "visit_text", "visit_audio", "visit_answer",
    "exams_text", "exams_audio", "exams_answer",
    "exam_kind_text", "exam_kind_audio", "exam_kind_answer",
    "availability", "offer", "selection", "confirmation", "revalidation",
    "booking", "calendar_visible", "patient_confirmation", "closing",
)
AUDIO_STAGES = {s for s in STAGES if s.endswith("_audio")}
TEXT_STAGES = {s for s in STAGES if s.endswith("_text")}
# Delivery claims only: neither provider authentication nor proof of recipient receipt.
OUTBOUND_DELIVERY_STAGES = ("presentation_image", "patient_confirmation", "closing")
# Optional, declared-only correlation of a pseudonymous slot within one run.
SLOT_ID_STAGES = ("offer", "selection", "confirmation", "revalidation",
                  "booking", "calendar_visible")
SLOT_REF = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
CORE_ANSWERS = ("motive_answer", "visit_answer", "exams_answer")
# Sanitized button codes and canonical persisted values from
# scripts/v6_intake_sequence.py; alternate labels are only presentation forms.
ANSWER_CHOICES = {
    "motive_answer": ("1", "2", "3", "avaliacao_ficticia", "limpeza_ficticia",
                      "revisao_ficticia", "avaliação", "avaliacao", "limpeza",
                      "revisão", "revisao"),
    "visit_answer": ("1", "2", "primeira_consulta", "primeira consulta", "retorno"),
}
# A partial trace can have zero contradictions without covering the solo path.
# This is a reporting invariant only, never a provider or pre-START gate.
MINIMUM_SOLO_STAGES = (
    "inbound", "presentation_image", "presentation_text", "presentation_audio",
    "motive_text", "motive_audio", "motive_answer",
    "visit_text", "visit_audio", "visit_answer",
    "exams_text", "exams_audio", "exams_answer", "availability", "offer",
    "selection", "confirmation", "revalidation", "booking", "calendar_visible",
    "patient_confirmation", "closing",
)


def _unique_pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON member")
        obj[key] = value
    return obj


def _invalid_constant(_value):
    raise ValueError("non-JSON number")


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return d if d.utcoffset() is not None else None
    except ValueError:
        return None


def _slot_identity_check(present, observed, missing, inconsistencies):
    """Only compare declared opaque refs; neither authenticate nor prove booking."""
    refs = {}
    for stage in SLOT_ID_STAGES:
        if observed(stage) and "slot_ref" in present[stage][1]:
            value = present[stage][1]["slot_ref"]
            refs[stage] = value if isinstance(value, str) and SLOT_REF.fullmatch(value) else None
    if not refs:
        return "NOT_ATTESTED"
    if len({value for value in refs.values() if value is not None}) > 1:
        inconsistencies.add("slot_identity_mismatch")
        return "MISMATCH"
    if len(refs) != len(SLOT_ID_STAGES) or any(value is None for value in refs.values()):
        missing.add("slot_correlation_evidence_incomplete")
        return "PARTIAL"
    return "MATCHED_DECLARATIONS"


def inspect(packet):
    """Output only fixed error codes and counts, never user-supplied values."""
    inconsistencies, review, missing = set(), set(), set()
    events = packet.get("events") if isinstance(packet, dict) else None
    if not isinstance(packet, dict):
        inconsistencies.add("invalid_packet")
        packet = {}
    if not isinstance(packet.get("run_id"), str) or not packet.get("run_id", "").strip():
        missing.add("run_id_missing")
    if not isinstance(packet.get("source_sha"), str) or not SHA.fullmatch(packet["source_sha"]):
        missing.add("source_sha_invalid")
    if packet.get("environment") != "TEST":
        missing.add("test_environment_not_attested")
    if not isinstance(events, list):
        missing.add("events_missing")
        events = []
    if len(events) > MAX_EVENTS:
        inconsistencies.add("too_many_events")
        events = events[:MAX_EVENTS]
    present = {}
    for e in events:
        if not isinstance(e, dict) or e.get("stage") not in STAGES:
            inconsistencies.add("invalid_stage")
            continue
        stage = e["stage"]
        if stage in present:
            inconsistencies.add("duplicate_stage_record")
            continue
        when = _time(e.get("occurred_at_utc"))
        if when is None:
            missing.add("timestamp_missing_or_invalid")
        if e.get("run_id") != packet.get("run_id") or e.get("source_sha") != packet.get("source_sha"):
            inconsistencies.add("cross_run_or_source_receipt")
        if e.get("outcome") != "observed":
            missing.add("not_observed")
        if stage in AUDIO_STAGES:
            delivery = e.get("delivery_status")
            if delivery not in ("delivered", "read", "played", "sent", "accepted", "failed", None):
                inconsistencies.add("invalid_audio_delivery_status")
        if stage in OUTBOUND_DELIVERY_STAGES:
            delivery = e.get("delivery_status")
            if delivery not in ("delivered", "read", "sent", "accepted", "failed", None):
                inconsistencies.add("invalid_outbound_delivery_status")
        if stage in TEXT_STAGES:
            delivery = e.get("delivery_status")
            if delivery not in ("delivered", "read", "sent", "accepted", "failed", None):
                inconsistencies.add("invalid_text_delivery_status")
        present[stage] = (when, e)

    def observed(stage):
        return stage in present and present[stage][0] is not None and present[stage][1].get("outcome") == "observed"

    # No events (or an early STOP) must not result in a successful CLI exit.
    # Missing steps are evidence gaps, not contradictions or failed providers.
    if any(not observed(stage) for stage in MINIMUM_SOLO_STAGES):
        missing.add("solo_path_evidence_incomplete")

    # Compare adjacent observed steps in the declared canonical V7 sequence.
    # This catches wrong question order even if all answers precede the offer.
    ordered = [stage for stage in STAGES if observed(stage)]
    if any(present[left][0] > present[right][0]
           for left, right in zip(ordered, ordered[1:])):
        inconsistencies.add("v7_stage_order_reversed")

    if observed("offer"):
        offer_at = present["offer"][0]
        for stage in ("presentation_image", "presentation_text", "presentation_audio", *CORE_ANSWERS):
            if not observed(stage):
                missing.add("pre_offer_evidence_missing")
            elif present[stage][0] > offer_at:
                inconsistencies.add("offer_precedes_required_step")
        # An observed answer without its button choice/canonical value does not
        # prove the patient answered the actual question. No raw value is logged.
        for stage, allowed in ANSWER_CHOICES.items():
            if observed(stage):
                value = present[stage][1].get("choice")
                value = value.strip().casefold() if isinstance(value, str) else None
                if value not in allowed:
                    missing.add(f"{stage}_choice_missing_or_invalid")
        # A recorded exams_answer without its choice cannot establish whether
        # the conditional exam-kind question was required. Accept canonical
        # button codes and explicit sanitized labels; never infer "no".
        if observed("exams_answer"):
            choice = present["exams_answer"][1].get("choice")
            choice = choice.strip().casefold() if isinstance(choice, str) else None
            if choice not in ("1", "2", "3", "yes", "sim", "no", "não", "nao",
                              "unknown", "não sei", "nao sei", "nao_sei", "não_sei"):
                missing.add("exams_choice_missing_or_invalid")
            elif choice in ("1", "yes", "sim"):
                for step in ("exam_kind_text", "exam_kind_audio", "exam_kind_answer"):
                    if not observed(step):
                        missing.add("conditional_question_evidence_missing")
                    elif present[step][0] > offer_at:
                        inconsistencies.add("offer_precedes_conditional_answer" if step == "exam_kind_answer"
                                            else "offer_precedes_required_step")
                if observed("exam_kind_answer"):
                    kind = present["exam_kind_answer"][1].get("choice")
                    kind = kind.strip().casefold() if isinstance(kind, str) else None
                    if kind not in ("1", "2", "3", "radiografia", "tomografia", "outro",
                                     "radiografia_ficticia", "tomografia_ficticia",
                                     "outro_exame_ficticio"):
                        missing.add("exam_kind_choice_missing_or_invalid")
            elif choice in ("2", "3", "no", "não", "nao", "unknown",
                                  "não sei", "nao sei", "nao_sei", "não_sei"):
                # Only a 'yes' answer justifies the conditional exam-kind prompt.
                # A declared prompt on 'no'/'unsure' contradicts the solo UX flow.
                if any(observed(step) for step in
                       ("exam_kind_text", "exam_kind_audio", "exam_kind_answer")):
                    inconsistencies.add("unexpected_conditional_question")
        if not observed("availability"):
            missing.add("availability_evidence_missing")
        elif present["availability"][0] > offer_at:
            inconsistencies.add("offer_precedes_availability")
    # Two explicit clicks cannot be inferred solely from two timestamps.
    # Evidence-quality check only: never authorizes a send or booking.
    for stage in ("selection", "confirmation"):
        if observed(stage):
            raw_choice = present[stage][1].get("choice")
            value = raw_choice.strip().casefold() if isinstance(raw_choice, str) else None
            if stage == "selection":
                # A button-code declaration must be an opaque sanitized token,
                # not free text or a patient identifier. Do not echo its value.
                valid = (isinstance(raw_choice, str)
                         and SLOT_REF.fullmatch(raw_choice.strip()) is not None)
            else:
                valid = value in ("1", "yes", "sim", "confirm", "confirmar",
                                  "confirmed", "confirmado")
            if not valid:
                missing.add(f"{stage}_choice_missing_or_invalid")

    # A missing attestation remains explicitly NOT_ATTESTED rather than a green proof.
    # These declarations are never trusted as signed/provider-backed evidence.
    slot_identity_check = _slot_identity_check(present, observed, missing, inconsistencies)

    for before, after in (("offer", "selection"), ("selection", "confirmation"),
                          ("confirmation", "revalidation"), ("revalidation", "booking"),
                          ("booking", "calendar_visible"),
                          ("calendar_visible", "patient_confirmation"),
                          ("patient_confirmation", "closing")):
        if observed(before) and observed(after) and present[before][0] > present[after][0]:
            inconsistencies.add("booking_sequence_reversed")
    if observed("patient_confirmation") and not observed("calendar_visible"):
        missing.add("calendar_visibility_evidence_missing")

    # A final FAILED audio receipt with a later step is a review alert, not proof
    # that the patient heard, missed, or was sent anything. ACCEPTED != delivered.
    for stage in AUDIO_STAGES:
        if not observed(stage):
            continue
        e = present[stage][1]
        # The stage sequence proves declared progress even when multiple
        # receipts have the same timestamp resolution (for example, seconds).
        # Timestamp reversals are detected separately above.
        later = any(observed(next_stage)
                    for next_stage in STAGES[STAGES.index(stage) + 1:])
        if later and e.get("delivery_status") == "failed":
            review.add("failed_audio_with_later_progress")
        elif later and e.get("delivery_status") not in ("delivered", "read", "played"):
            review.add("audio_delivery_unverified")

    # A declared send/observation is not the same as a delivered welcome image,
    # booking confirmation, or final closing message. Missing/accepted/failed transport claims
    # require offline review, including for the terminal confirmation stage.
    for stage in OUTBOUND_DELIVERY_STAGES:
        if not observed(stage):
            continue
        delivery = present[stage][1].get("delivery_status")
        if delivery == "failed":
            review.add(f"{stage}_delivery_failed")
        elif delivery not in ("delivered", "read"):
            review.add(f"{stage}_delivery_unverified")

    # Only EXPLICIT text transport claims are evaluated. A missing status in
    # legacy sanitized traces remains neutral; it does not prove delivery.
    # Provider origin/authentication is not established by this offline audit.
    for stage in TEXT_STAGES:
        if not observed(stage):
            continue
        delivery = present[stage][1].get("delivery_status")
        if delivery == "failed":
            review.add(f"{stage}_delivery_failed")
        elif delivery in ("sent", "accepted"):
            review.add(f"{stage}_delivery_unverified")

    # An audio warning must not hide a missing booking/question receipt.
    # Keep all review flags in output even when incomplete evidence takes priority.
    if inconsistencies:
        classification = "INCONSISTENT"
    elif missing:
        classification = "INCOMPLETE"
    elif review:
        classification = "REVIEW_REQUIRED"
    else:
        classification = "NO_CONTRADICTION_ON_DECLARED_FIELDS"
    return {"classification": classification, "inconsistencies": sorted(inconsistencies),
            "review_flags": sorted(review), "missing_evidence": sorted(missing),
            "observed_stages": sum(observed(s) for s in STAGES),
            "slot_identity_check": slot_identity_check,
            "v7_homologated": False, "scope": "offline_sanitized_trace_only"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path, help="Local sanitized JSON file (no PII)")
    args = parser.parse_args(argv)
    try:
        with args.packet.open("rb") as handle:
            raw = handle.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("packet too large")
        packet = json.loads(raw, object_pairs_hook=_unique_pairs,
                            parse_constant=_invalid_constant)
        result = inspect(packet)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["classification"] == "NO_CONTRADICTION_ON_DECLARED_FIELDS" else 1
    except (OSError, ValueError, UnicodeError, RecursionError) as exc:
        # Do not echo filesystem path, JSON string, or sensitive contents.
        print(json.dumps({"classification": "INVALID_INPUT", "reason": type(exc).__name__,
                          "v7_homologated": False}, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
