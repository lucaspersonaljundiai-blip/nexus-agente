"""Optional, offline *consistency* check for a sanitized NEXUS M0 evidence packet.

This does not verify provider receipts, ownership, consent, or runtime behavior.
It never declares M0/G01-G10 accepted. It must not become a pre-run gate.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit

STAGES = (
    "inbound", "briefing", "calendar_read", "offer", "selection",
    "confirmation", "revalidation", "booking_commit",
    "calendar_event_visible", "patient_confirmation",
)
DECISION_STAGES = ("offer", "selection", "confirmation")
# The optional offline packet contains only ten sanitized stage descriptors.
# Bound reads to prevent untrusted local evidence files from exhausting memory.
MAX_PACKET_BYTES = 1024 * 1024
SHA_RE = re.compile(r"[a-fA-F0-9]{40}\Z")


def _unique_json_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate decoded JSON member names, even in nested objects.

    The default parser silently retains the last value, potentially hiding
    conflicting identifiers or receipts. Never echo member data on error.
    """
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object member")
        result[key] = value
    return result


def _reject_non_json_constant(_value: str) -> None:
    """Reject NaN/Infinity accepted by Python but forbidden by JSON."""
    raise ValueError("invalid non-JSON numeric constant")


def _instant(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return timestamp if timestamp.tzinfo is not None and timestamp.utcoffset() is not None else None


def _valid_receipt_link(value: Any) -> bool:
    """Check basic HTTPS URL syntax only; never fetch or attest the receipt."""
    if (not isinstance(value, str) or value != value.strip()
            or any(ch.isspace() or ord(ch) < 0x20
                   or 0x7F <= ord(ch) <= 0x9F or ch == "\\" for ch in value)):
        return False
    try:
        parsed = urlsplit(value)
        port = parsed.port  # Raises ValueError for nonnumeric/out-of-range ports.
        return (parsed.scheme == "https" and bool(parsed.hostname)
                and (port is None or port > 0)
                and parsed.username is None and parsed.password is None)
    except ValueError:  # Invalid bracketed IPv6 or malformed authority.
        return False


def inspect(packet: Any) -> dict[str, Any]:
    """Return only non-sensitive stage names/code strings; never echo raw receipts."""
    incomplete: set[str] = set()
    inconsistent: set[str] = set()
    if not isinstance(packet, dict):
        return {"classification": "INCONSISTENT", "issues": ["invalid_packet"],
                "observed_stages": 0, "required_stages": len(STAGES),
                "m0_homologated": False, "scope": "offline_consistency_only"}

    run_id, sha = packet.get("run_id"), packet.get("source_sha")
    if not isinstance(run_id, str) or not run_id.strip():
        incomplete.add("missing_run_id")
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        incomplete.add("missing_or_invalid_source_sha")
    if packet.get("environment") != "TEST":
        incomplete.add("test_environment_not_attested")

    raw_events = packet.get("events")
    if not isinstance(raw_events, list):
        raw_events = []
        incomplete.add("events_missing_or_invalid")
    by_stage: dict[str, dict[str, Any]] = {}
    operation_refs: set[str] = set()
    for item in raw_events:
        if not isinstance(item, dict) or item.get("stage") not in STAGES:
            inconsistent.add("invalid_event_stage")
            continue
        stage = item["stage"]
        if stage in by_stage:
            inconsistent.add("duplicate_stage_record")
        by_stage[stage] = item
        if item.get("run_id") != run_id or item.get("source_sha") != sha:
            inconsistent.add("cross_run_or_source_evidence")
        # Optional per-event environment must not contradict the packet.
        # Missing fields stay valid for legacy sanitized packets.
        if "environment" in item and item["environment"] != packet.get("environment"):
            inconsistent.add("cross_environment_evidence")
        # A common run/SHA alone does not prove one operation. Where present,
        # reject explicit contradictory opaque operation references; legacy
        # packets remain admissible to human review without this optional field.
        if "operation_ref" in item:
            ref = item["operation_ref"]
            if not isinstance(ref, str) or not ref.strip():
                incomplete.add("invalid_optional_operation_ref")
            else:
                operation_refs.add(ref)
        if not _instant(item.get("occurred_at_utc")):
            incomplete.add("missing_or_invalid_event_timestamp")
        if item.get("outcome") != "observed":
            incomplete.add("unobserved_event_stage")
        url = item.get("receipt_url")
        if not _valid_receipt_link(url):
            incomplete.add("missing_sanitized_evidence_link")

    # Optional, sanitized FINAL status for the SAME offered WhatsApp message.
    # API acceptance alone is not proof of handset delivery. A reported
    # terminal failure contradicts claimed signed choices of that same offer,
    # but does not turn a legitimately aborted run into a completed M0.
    offer_record = by_stage.get("offer")
    if offer_record is not None and "delivery_status" in offer_record:
        status = offer_record["delivery_status"]
        allowed = ("accepted_by_api", "sent", "delivered", "read",
                   "failed", "unknown")
        if status not in allowed:
            incomplete.add("invalid_optional_offer_delivery_status")
        elif status == "failed":
            failed_ref = offer_record.get("offer_ref")
            if isinstance(failed_ref, str) and failed_ref.strip():
                for stage in ("selection", "confirmation"):
                    later = by_stage.get(stage)
                    if (later is not None
                            and later.get("offer_ref") == failed_ref
                            and later.get("outcome") == "observed"):
                        inconsistent.add("failed_offer_with_observed_decision")

    if len(operation_refs) > 1:
        inconsistent.add("cross_operation_evidence")

    missing = [stage for stage in STAGES if stage not in by_stage]
    if missing:
        incomplete.add("missing_required_stages")

    # A claim is committed before provider I/O, but V6's final CONFIRMED
    # booking is committed AFTER verified Google readback (and may be
    # reconciled after the offer TTL without another provider POST).
    # Keep the legacy claim interpretation by default; opt into finalization
    # semantics explicitly without changing M0's ten documentary stages.
    booking = by_stage.get("booking_commit")
    booking_phase = booking.get("commit_phase", "claim") if booking else "claim"
    if booking_phase not in ("claim", "final_confirmed"):
        incomplete.add("invalid_booking_commit_phase")

    # Only a documentary causality check. Sources, clocks, transaction order and
    # any external execution fence still require independent verification.
    sequence = list(STAGES)
    if booking_phase == "final_confirmed" and booking and "calendar_event_visible" in by_stage:
        booked_at = _instant(booking.get("occurred_at_utc"))
        visible_at = _instant(by_stage["calendar_event_visible"].get("occurred_at_utc"))
        # Google readback and UI visibility can be observed on either side of
        # the local final commit. Both must still follow revalidation and
        # precede the final patient message.
        if booked_at is not None and visible_at is not None and visible_at < booked_at:
            index = sequence.index("booking_commit")
            sequence[index], sequence[index + 1] = sequence[index + 1], sequence[index]
    ordered_instants = [
        (stage, _instant(by_stage[stage].get("occurred_at_utc")))
        for stage in sequence if stage in by_stage
    ]
    known_instants = [(stage, moment) for stage, moment in ordered_instants
                      if moment is not None]
    if any(previous > current for (_, previous), (_, current)
           in zip(known_instants, known_instants[1:])):
        inconsistent.add("nonmonotonic_m0_stage_sequence")

    if all(stage in by_stage for stage in DECISION_STAGES):
        offer, selected, confirmed = [by_stage[s] for s in DECISION_STAGES]
        for field in ("offer_ref", "slot_ref"):
            vals = [e.get(field) for e in (offer, selected, confirmed)]
            if any(not isinstance(v, str) or not v.strip() for v in vals):
                incomplete.add("missing_opaque_offer_or_slot_ref")
            elif len(set(vals)) != 1:
                inconsistent.add("offer_or_slot_changed_between_decisions")

        # An explicit post-decision reference must not silently switch the
        # offered slot/offer during revalidation, booking, or receipt.
        # These fields remain OPTIONAL for older sanitized evidence packets.
        for field in ("offer_ref", "slot_ref"):
            original = offer.get(field)
            if not isinstance(original, str) or not original.strip():
                continue  # Existing decision-stage validation reports this.
            for later in ("revalidation", "booking_commit",
                          "calendar_event_visible", "patient_confirmation"):
                record = by_stage.get(later)
                if record is None or field not in record:
                    continue
                observed = record[field]
                if not isinstance(observed, str) or not observed.strip():
                    incomplete.add("invalid_optional_post_decision_ref")
                elif observed != original:
                    inconsistent.add("offer_or_slot_changed_after_confirmation")

        times = [_instant(e.get("occurred_at_utc")) for e in (offer, selected, confirmed)]
        if all(times) and not (times[0] <= times[1] <= times[2]):
            inconsistent.add("nonmonotonic_offer_selection_confirmation")
        expires = _instant(offer.get("expires_at_utc"))
        if expires is None or offer.get("ttl_seconds") != 300:
            incomplete.add("ttl_300_not_evidenced")
        elif times[0]:
            # A syntactically valid ISO year near datetime.max can overflow
            # when adding the TTL. Treat such evidence as inconsistent,
            # rather than allowing untrusted JSON to crash this offline tool.
            try:
                expected_expiry = times[0] + timedelta(seconds=300)
            except OverflowError:
                inconsistent.add("offer_expiry_mismatch_300s")
            else:
                # Aware datetime comparison normalizes timezone offsets.
                if expires != expected_expiry:
                    inconsistent.add("offer_expiry_mismatch_300s")
        if expires and times[0] and expires <= times[0]:
            inconsistent.add("nonpositive_offer_lifetime")
        if expires and times[2] and times[2] >= expires:
            # Fail closed at the exact expiry boundary, per #47.
            inconsistent.add("confirmation_at_or_after_expiry")
        if expires and booking_phase != "final_confirmed" and "booking_commit" in by_stage:
            committed_at = _instant(by_stage["booking_commit"].get("occurred_at_utc"))
            if committed_at and committed_at >= expires:
                # Legacy claim/prewrite commit must precede expiry.
                # A *final* confirmed booking after verified Google readback
                # may be reconciled later; never confuse it with a new POST.
                inconsistent.add("booking_commit_at_or_after_expiry")

    classification = ("INCONSISTENT" if inconsistent else
                      "INCOMPLETE" if incomplete else
                      "CONSISTENT_FOR_HUMAN_REVIEW")
    return {
        "classification": classification,
        "issues": sorted(inconsistent | incomplete),
        "missing_stages": missing,
        # Count only UNIQUE stages explicitly declared observed; a present
        # but unobserved descriptor must not inflate this QA metric.
        # This is a local claim count, never provider attestation.
        "observed_stages": sum(
            event.get("outcome") == "observed" for event in by_stage.values()
        ),
        "required_stages": len(STAGES),
        "m0_homologated": False,
        "scope": "offline_consistency_only",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path, help="Local sanitized TEST JSON; no provider calls")
    args = parser.parse_args()
    try:
        with args.packet.open("rb") as stream:
            raw = stream.read(MAX_PACKET_BYTES + 1)
        if len(raw) > MAX_PACKET_BYTES:
            raise ValueError("evidence packet exceeds size limit")
        packet = json.loads(raw.decode("utf-8"),
                            object_pairs_hook=_unique_json_object_pairs,
                            parse_constant=_reject_non_json_constant)
        result = inspect(packet)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError, ValueError):
        # Deeply nested JSON may exhaust recursion; huge integer literals may
        # raise ValueError due to Python's integer-string conversion limit.
        # Never echo filenames, file contents, parser snippets or possible secrets.
        result = {"classification": "INCONSISTENT", "issues": ["unreadable_or_invalid_json"],
                  "m0_homologated": False, "scope": "offline_consistency_only"}
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["classification"] == "CONSISTENT_FOR_HUMAN_REVIEW" else 2


if __name__ == "__main__":
    raise SystemExit(main())
