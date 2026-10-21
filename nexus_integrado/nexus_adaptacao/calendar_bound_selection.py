"""Offline-only, calendar-bound first-click confirmation contract for NEXUS.

The original signed selection already binds clinic, patient, slot, times and
professional. This second envelope also binds the *calendar ID* of the clinic
where the fictional offer originated. A valid first click cannot be reused on
another calendar of the SAME clinic even when slot ID, professional and time
coincide.

Attestation is caller supplied; no Google OAuth, provider read, real calendar
lock, outbound delivery, booking or customer invoice occurs here.
"""
from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import hmac
import json
import re

from .availability_contract import (
    CalendarView, seal_slot_selection, revalidate_slot_selection,
)
from .calendar_source_gate import CalendarSource, prepare_readonly_offer

_TOKEN = re.compile(r"[A-Za-z0-9_-]+\.[0-9a-f]{64}\Z")
_MAX_SIZE = 8192


def _validate_inputs(*, view: CalendarView, source: CalendarSource,
                     clinic_id: str, allowed_calendar_ids: tuple[str, ...],
                     now: datetime, secret: bytes) -> None:
    if type(secret) is not bytes or len(secret) < 32:
        raise ValueError("Segredo de seleção insuficiente")
    if not isinstance(source, CalendarSource) or source.provider != "offline_mock":
        raise PermissionError("Apenas agenda fictícia pode participar")
    prepare_readonly_offer(
        view, source, clinic_id=clinic_id,
        allowed_calendar_ids=allowed_calendar_ids, now=now)


def _calendar_fingerprint(secret: bytes, clinic: str, calendar_id: str) -> str:
    domain = ("nexus.mock.calendar-binding.v1\0" + clinic + "\0" +
              calendar_id).encode("utf-8")
    return hmac.new(secret, domain, hashlib.sha256).hexdigest()


def _decode_unique(pairs: list[tuple[str, object]]) -> dict:
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("Campo duplicado")
        out[key] = value
    return out


def seal_calendar_bound_selection(*, view: CalendarView, source: CalendarSource,
                                  clinic_id: str,
                                  allowed_calendar_ids: tuple[str, ...],
                                  slot_id: str, patient_reference: str,
                                  now: datetime, secret: bytes,
                                  lifetime_seconds: int = 180) -> str:
    """Make a server-side synthetic first-click capability, NOT a booking."""
    _validate_inputs(view=view, source=source, clinic_id=clinic_id,
                     allowed_calendar_ids=allowed_calendar_ids,
                     now=now, secret=secret)
    inner = seal_slot_selection(
        view, slot_id=slot_id, patient_reference=patient_reference,
        now=now, secret=secret, lifetime_seconds=lifetime_seconds)
    body = {
        "v": 1,
        "inner": inner,
        "calendar_binding": _calendar_fingerprint(
            secret, clinic_id, source.calendar_id),
    }
    payload = base64.urlsafe_b64encode(json.dumps(
        body, sort_keys=True, separators=(",", ":"),
        allow_nan=False).encode("utf-8")).rstrip(b"=").decode("ascii")
    signature = hmac.new(secret, payload.encode("ascii"),
                         hashlib.sha256).hexdigest()
    token = payload + "." + signature
    if len(token) > _MAX_SIZE:
        raise ValueError("Seleção excessivamente grande")
    return token


def revalidate_calendar_bound_selection(*, token: str,
                                        refreshed_view: CalendarView,
                                        refreshed_source: CalendarSource,
                                        clinic_id: str,
                                        allowed_calendar_ids: tuple[str, ...],
                                        patient_reference: str,
                                        now: datetime, secret: bytes) -> dict:
    """Check a NEW mock read of the SAME calendar and exact professional.

    The caller's attestation is not trusted provider evidence. The result is
    strictly a first-click revalidation: explicit second click, freshness and
    protected provider booking transaction are still external prerequisites.
    """
    _validate_inputs(view=refreshed_view, source=refreshed_source,
                     clinic_id=clinic_id,
                     allowed_calendar_ids=allowed_calendar_ids,
                     now=now, secret=secret)
    if (type(token) is not str or len(token) > _MAX_SIZE or
            not _TOKEN.fullmatch(token)):
        raise ValueError("Seleção assinada inválida")
    raw, signature = token.rsplit(".", 1)
    expected = hmac.new(secret, raw.encode("ascii"),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise PermissionError("Assinatura da seleção não confere")
    try:
        decoded = base64.urlsafe_b64decode(raw + "="*(-len(raw) % 4))
        envelope = json.loads(decoded.decode("utf-8"),
                              object_pairs_hook=_decode_unique)
        if (type(envelope) is not dict or
                set(envelope) != {"v","inner","calendar_binding"} or
                type(envelope["v"]) is not int or envelope["v"] != 1 or
                type(envelope["inner"]) is not str or
                type(envelope["calendar_binding"]) is not str):
            raise ValueError("Formato de seleção inválido")
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError,
            TypeError) as exc:
        raise ValueError("Envelope de seleção inválido") from exc
    actual = _calendar_fingerprint(
        secret, clinic_id, refreshed_source.calendar_id)
    if not hmac.compare_digest(envelope["calendar_binding"], actual):
        raise PermissionError("Agenda de origem diferente da seleção")
    inner = revalidate_slot_selection(
        envelope["inner"], refreshed_view,
        patient_reference=patient_reference, now=now, secret=secret)
    return {
        "selected_slot_id": inner["slot_id"],
        "first_click_valid": inner["first_click_valid"],
        "clinic_bound": True,
        "calendar_id_bound": True,
        "professional_bound": True,
        "requires_separate_explicit_confirmation": True,
        "google_oauth_verified": False,
        "external_calendar_write_authorized": False,
        "booking_confirmed": False,
        "messages_sent": 0,
        "patients_billed": 0,
        "simulation_only": True,
    }
