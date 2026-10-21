"""Signed OFFLINE clinic-to-lead binding for six-front sales preflight.

Never proves real business authorization, OAuth, opt-in or consent. This only
prevents the demo integrator from accidentally reusing the same business lead
in another clinic's confidential commercial decision. No outbound contact.
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re

_CLINIC = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_LEAD = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
_TOKEN = re.compile(r"[A-Za-z0-9_-]+\.[0-9a-f]{64}\Z")
_MAX_SIZE = 2048
_PREFIX = "nexus.mock.b2b-scope.v1"


def _aware_utc(value: datetime) -> datetime:
    if (not isinstance(value, datetime) or value.tzinfo is None
            or value.utcoffset() is None):
        raise ValueError("Relógio com fuso obrigatório")
    return value.astimezone(timezone.utc)


def _valid_identifiers(clinic_id: str, lead_id: str) -> None:
    if (type(clinic_id) is not str or not _CLINIC.fullmatch(clinic_id)
            or type(lead_id) is not str or not _LEAD.fullmatch(lead_id)):
        raise ValueError("Vínculo de lead fictício inválido")


def _valid_key(secret: bytes) -> None:
    if type(secret) is not bytes or len(secret) < 32:
        raise ValueError("Chave fictícia inadequada")


def _distinct(pairs: list[tuple[str, object]]) -> dict:
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("Campo de vínculo duplicado")
        data[key] = value
    return data


def seal_mock_lead_scope(*, clinic_id: str, lead_id: str,
                         now: datetime, secret: bytes,
                         lifetime_seconds: int = 300) -> str:
    """Issue one synthetically signed tenant/lead pairing; no permissions."""
    _valid_identifiers(clinic_id, lead_id)
    _valid_key(secret)
    now_utc = _aware_utc(now)
    if (type(lifetime_seconds) is not int or
            not 1 <= lifetime_seconds <= 3600):
        raise ValueError("Validade de vínculo inválida")
    payload = {
        "kind": _PREFIX,
        "clinic": clinic_id,
        "lead": lead_id,
        "issued": now_utc.isoformat(),
        "expires": (now_utc+timedelta(seconds=lifetime_seconds)).isoformat(),
    }
    body = base64.urlsafe_b64encode(json.dumps(
        payload,sort_keys=True,separators=(",",":")).encode("utf-8")
    ).rstrip(b"=").decode("ascii")
    signature = hmac.new(secret,body.encode("ascii"),hashlib.sha256).hexdigest()
    result = body+"."+signature
    if len(result)>_MAX_SIZE:
        raise ValueError("Vínculo excede limite")
    return result


def validate_mock_lead_scope(*, token: str, clinic_id: str, lead_id: str,
                             now: datetime, secret: bytes) -> dict:
    """Validate tenant binding; caller must independently check B2B opt-in."""
    _valid_identifiers(clinic_id,lead_id)
    _valid_key(secret)
    now_utc = _aware_utc(now)
    if (type(token) is not str or not 1<=len(token)<=_MAX_SIZE or
            not _TOKEN.fullmatch(token)):
        raise ValueError("Token fictício inválido")
    body, signature = token.rsplit(".",1)
    expected = hmac.new(secret,body.encode("ascii"),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature,expected):
        raise PermissionError("Vínculo de clínica não autenticado")
    try:
        raw=base64.urlsafe_b64decode(body+"="*(-len(body)%4))
        if len(raw)>1024:
            raise ValueError("Vínculo excede limite")
        data=json.loads(raw.decode("utf-8"),object_pairs_hook=_distinct)
    except (ValueError,UnicodeDecodeError,TypeError) as exc:
        raise ValueError("Formato de vínculo inválido") from None
    if (type(data) is not dict or
            set(data)!={"kind","clinic","lead","issued","expires"} or
            data["kind"]!=_PREFIX or
            type(data["clinic"]) is not str or
            type(data["lead"]) is not str or
            type(data["issued"]) is not str or
            type(data["expires"]) is not str):
        raise ValueError("Formato de vínculo inválido")
    if (not hmac.compare_digest(data["clinic"],clinic_id) or
            not hmac.compare_digest(data["lead"],lead_id)):
        raise PermissionError("Oportunidade comercial de outra clínica")
    try:
        issued=_aware_utc(datetime.fromisoformat(data["issued"]))
        expires=_aware_utc(datetime.fromisoformat(data["expires"]))
    except (ValueError,TypeError) as exc:
        raise ValueError("Período de vínculo inválido") from None
    if (issued>now_utc or now_utc>=expires or
            expires<=issued or
            expires-issued>timedelta(hours=1)):
        raise ValueError("Vínculo comercial expirado ou inconsistente")
    return {
        "clinic_and_lead_bound": True,
        "business_contact_permission_verified_here": False,
        "real_pilot_authorized": False,
        "outbound_contacts": 0,
        "simulation_only": True,
    }
