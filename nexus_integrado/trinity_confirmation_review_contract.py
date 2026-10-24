"""Offline shape audit for a proposed patient-confirmation producer handoff.

NOT a signature verifier, consent issuer, worker authorizer, DB read or booking
permission. Inputs can be fabricated; passing this audit never proves that a
patient confirmed, a database committed, or Google WRITE is delegated.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from zoneinfo import ZoneInfo

_COMMAND_LABELS = frozenset((
    "operator_id", "patient_ref", "google_account", "service_id", "slot_id",
    "time_zone", "schedule_version", "confirmation_ref", "idempotency_key",
    "clinic_id", "calendar_id", "professional_id", "unit_id", "booking_id",
    "operation_id", "operation",
))
_COMMAND_KEYS = _COMMAND_LABELS | {"start", "end", "expected_etag", "schema_version"}
_SELECTION_KEYS = frozenset((
    "clinic_id", "patient_ref", "service_id", "professional_id", "unit_id",
    "calendar_id", "google_account", "slot_id", "start", "end", "time_zone",
    "schedule_version", "booking_id",
))
_POLICY_KEYS = frozenset((
    "clinic_id", "professional_id", "unit_id", "service_id", "revision",
    "source_ref", "config_digest", "buffer_before_seconds", "buffer_after_seconds",
))
_OFFER_KEYS = _SELECTION_KEYS | {"command_sha256", "offer_ref", "expires_at",
                                  "policy_revision", "policy_source_ref", "config_digest"}
_SOURCE_KEYS = frozenset((
    "clinic_id", "patient_ref", "confirmation_ref", "command_sha256",
    "offer_ref", "inbound_event_ref", "source_message_ref", "patient_action",
    "received_at", "confirmed_at", "committed_confirmation_ref",
))


def _labels(items):
    return all(type(value) is str and 1 <= len(value) <= 250 and
               all(33 <= ord(char) <= 126 for char in value) for value in items)


def _keys(obj, allowed, name):
    if type(obj) is not dict or obj.keys() != allowed:
        raise ValueError(f"{name}: unexpected or missing fields")


def _time(value):
    if type(value) is not str:
        raise ValueError("time must be a string")
    try:
        dt = datetime.fromisoformat(value)
    except (ValueError, TypeError) as exc:
        raise ValueError("invalid instant") from exc
    if (dt.tzinfo is None or dt.utcoffset() != timedelta(0)
            or dt.isoformat(timespec="microseconds") != value):
        raise ValueError("UTC microsecond instant required")
    return dt


def _unique_pairs(pairs):
    out = {}
    for name, value in pairs:
        if name in out:
            raise ValueError("duplicate canonical command field")
        out[name] = value
    return out


def check_confirmation_review_packet(canonical_command, *, offer, source, policy):
    """Reject inconsistent *synthetic paperwork*; NEVER return authority.

    This does not authenticate the source, verify independent database reads,
    ensure immutability, or evaluate current clinic Google-write delegation.
    Those must be independently implemented and evidenced by their owners.
    """
    if type(canonical_command) is not str or len(canonical_command) > 16384:
        raise ValueError("invalid canonical command")
    try:
        command = json.loads(canonical_command, object_pairs_hook=_unique_pairs,
                             parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite")))
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid canonical command") from exc
    _keys(command, _COMMAND_KEYS, "command")
    if (json.dumps(command, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            != canonical_command or not _labels(command[k] for k in _COMMAND_LABELS)
            or command["operation"] != "create" or type(command["schema_version"]) is not int
            or command["schema_version"] != 2
            or command["expected_etag"] is not None):
        raise ValueError("invalid CREATE canonical command")
    try:
        ZoneInfo(command["time_zone"])
    except (KeyError, ValueError) as exc:
        raise ValueError("invalid timezone") from exc
    start, end = _time(command["start"]), _time(command["end"])
    if not timedelta(0) < end - start <= timedelta(days=1):
        raise ValueError("invalid CREATE duration")

    _keys(offer, _OFFER_KEYS, "offer")
    _keys(source, _SOURCE_KEYS, "source")
    _keys(policy, _POLICY_KEYS, "policy")
    digest = hashlib.sha256(canonical_command.encode("utf-8")).hexdigest()
    for label in _SELECTION_KEYS:
        if offer[label] != command[label]:
            raise ValueError("offer selection differs from command")
    if (not _labels((offer["offer_ref"], source["offer_ref"],
                    source["inbound_event_ref"], source["source_message_ref"],
                    source["committed_confirmation_ref"], policy["revision"],
                    policy["source_ref"]))
            or source["patient_action"] != "explicit_confirm"
            or source["offer_ref"] != offer["offer_ref"]
            or source["clinic_id"] != command["clinic_id"]
            or source["patient_ref"] != command["patient_ref"]
            or source["confirmation_ref"] != command["confirmation_ref"]
            or offer["command_sha256"] != digest
            or source["command_sha256"] != digest):
        raise ValueError("confirmation source not structurally bound")
    if (any(policy[k] != command[k] for k in
            ("clinic_id", "professional_id", "unit_id", "service_id"))
            or offer["policy_revision"] != policy["revision"]
            or offer["policy_source_ref"] != policy["source_ref"]
            or offer["config_digest"] != policy["config_digest"]
            or type(policy["config_digest"]) is not str
            or len(policy["config_digest"]) != 64
            or any(c not in "0123456789abcdef" for c in policy["config_digest"])):
        raise ValueError("policy provenance not structurally bound")
    for name in ("buffer_before_seconds", "buffer_after_seconds"):
        value = policy[name]
        if type(value) is not int or not 0 <= value <= 86400:
            raise ValueError("invalid buffer policy")
    # Structural fingerprint only: a trusted configuration store must still
    # attest its origin and revision. Merely copying a caller's digest is unsafe.
    material = {key: policy[key] for key in _POLICY_KEYS - {"config_digest"}}
    expected_config_digest = hashlib.sha256(json.dumps(material, sort_keys=True,
        separators=(",", ":"), ensure_ascii=True).encode("utf-8")).hexdigest()
    if policy["config_digest"] != expected_config_digest:
        raise ValueError("buffer policy fingerprint mismatch")
    received = _time(source["received_at"])
    confirmed = _time(source["confirmed_at"])
    expires = _time(offer["expires_at"])
    if not received <= confirmed < expires:
        raise ValueError("confirmation outside offered lifetime")
    # Deliberately no success/authorized boolean or digest returned.
    return None
