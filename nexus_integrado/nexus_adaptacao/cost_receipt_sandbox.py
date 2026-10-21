"""Signed, MOCK-ONLY transport-cost evidence for the internal NEXUS budget.

Meta delivery-status webhooks do NOT provide an authoritative per-message BRL
cost. This fixture authenticates only synthetic results produced by an offline
test signer; it is NOT provider evidence, not a Meta API implementation, and
never contacts a patient or creates an invoice.

This bridge binds a simulated provider result to one clinic, an immutable
opaque cost intent and a mock message ID. It checks signature over RAW bytes
BEFORE any JSON parsing and delegates idempotent budget decisions to
MessageCostLedger. It never logs/returns raw bodies or signing secrets.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import hmac
import json
import re

from .message_cost_ledger import MessageCostLedger, _CLINIC, _OPERATION, _micros

_SIGNATURE = re.compile(r"sha256=[0-9a-f]{64}\Z")
_MESSAGE = re.compile(r"mock-msg-[0-9a-f]{32}\Z")
_MONEY = re.compile(r"(0|[1-9][0-9]{0,6})(\.[0-9]{1,6})?\Z")
_FIELDS = frozenset({
    "kind", "clinic_id", "operation_id", "message_id",
    "status", "actual_brl", "occurred_at",
})
_MAX_SIZE = 2048
_MAX_AGE = timedelta(hours=24)
_FUTURE_TOLERANCE = timedelta(seconds=30)


def mock_message_id_for_intent(*, fixture_signing_key: bytes,
                               clinic_id: str, operation_id: str) -> str:
    """Bind one test message to one clinic + immutable opaque cost intent.

    This is strictly a deterministic fixture identifier, not a Meta wamid.
    Only trusted test code should hold the key. Reusing a valid HMAC envelope
    with a message belonging to a different operation must fail closed.
    """
    if (type(fixture_signing_key) is not bytes or
            len(fixture_signing_key) < 32 or
            not isinstance(clinic_id, str) or not _CLINIC.fullmatch(clinic_id) or
            not isinstance(operation_id, str) or
            not _OPERATION.fullmatch(operation_id)):
        raise ValueError("Identidade fictícia inválida")
    data = ("nexus.mock.transport-message.v1\\0" + clinic_id + "\\0" +
            operation_id).encode("utf-8")
    digest = hmac.new(fixture_signing_key, data, hashlib.sha256).hexdigest()[:32]
    return "mock-msg-" + digest


def _reject_duplicate_fields(pairs: list[tuple[str, object]]) -> dict:
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError("Campo duplicado no recibo")
        record[key] = value
    return record


class OfflineCostReceiptGateway:
    """Strict opt-in fixture, NOT a real transport adapter.

    Require a unique 32+ byte secret per fictitious clinic. The test signer
    must be independent of user-supplied webhook content. The ledger is
    scoped by clinic as well. Actual billing records are not read or altered.
    """

    def __init__(self, ledger: MessageCostLedger, *, clinic_id: str,
                 fixture_signing_key: bytes):
        if not isinstance(ledger, MessageCostLedger):
            raise TypeError("Ledger interno obrigatório")
        if not isinstance(clinic_id, str) or not _CLINIC.fullmatch(clinic_id):
            raise ValueError("Clínica inválida")
        if (type(fixture_signing_key) is not bytes or
                len(fixture_signing_key) < 32):
            raise ValueError("Chave fictícia de 32+ bytes obrigatória")
        self._ledger = ledger
        self._clinic = clinic_id
        self._key = fixture_signing_key

    def ingest(self, *, raw: bytes, signature: str, now: datetime) -> dict:
        """Reconcile one fictitious cost outcome; never dispatch any message.

        status=accepted: record synthetic actual expense, including overruns.
        status=failed_before_send: release only an unambiguous reservation.
        status=unknown: persist review_required with budget still occupied.
        An uncertain reservation cannot be falsely released by a later 'failed'
        result; human resolution is required.
        """
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Relógio com fuso obrigatório")
        if type(raw) is not bytes or not 0 < len(raw) <= _MAX_SIZE:
            raise ValueError("Recibo fictício vazio ou grande demais")
        if not isinstance(signature, str) or not _SIGNATURE.fullmatch(signature):
            raise PermissionError("Assinatura ausente ou inválida")
        expected = "sha256=" + hmac.new(self._key, raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise PermissionError("Assinatura fictícia não confere")
        try:
            data = json.loads(raw.decode("utf-8"),
                              object_pairs_hook=_reject_duplicate_fields)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Recibo fictício malformado") from exc
        if type(data) is not dict or set(data) != _FIELDS:
            raise ValueError("Recibo fictício com campos ausentes ou adicionais")
        if data["kind"] != "nexus.mock.transport_cost.v1":
            raise ValueError("Somente resultados do transporte fictício")
        if data["clinic_id"] != self._clinic:
            raise PermissionError("Recibo pertence a outra clínica")
        if (not isinstance(data["operation_id"], str) or
                not _OPERATION.fullmatch(data["operation_id"])):
            raise ValueError("Operação anônima inválida")
        if (not isinstance(data["message_id"], str) or
                not _MESSAGE.fullmatch(data["message_id"])):
            raise ValueError("Exige identificador de mensagem fictícia")
        expected_message = mock_message_id_for_intent(
            fixture_signing_key=self._key, clinic_id=self._clinic,
            operation_id=data["operation_id"])
        if not hmac.compare_digest(data["message_id"], expected_message):
            raise PermissionError("Mensagem fictícia não corresponde à operação")
        if data["status"] not in ("accepted", "failed_before_send", "unknown"):
            raise ValueError("Resultado fictício desconhecido")
        if type(data["actual_brl"]) is not str or not _MONEY.fullmatch(data["actual_brl"]):
            raise ValueError("Custo fictício monetário inválido")
        cost = _micros(data["actual_brl"], allow_zero=True,
                       maximum=Decimal("10000"))
        if data["status"] != "accepted" and cost != 0:
            raise ValueError("Falha ou incerteza não pode trazer custo confirmado")
        if type(data["occurred_at"]) is not str or len(data["occurred_at"]) > 40:
            raise ValueError("Horário fictício inválido")
        try:
            occurred = datetime.fromisoformat(data["occurred_at"].replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Horário fictício inválido") from exc
        if occurred.tzinfo is None or occurred.utcoffset() is None:
            raise ValueError("Recibo fictício precisa de fuso horário")
        lag = now.astimezone(timezone.utc) - occurred.astimezone(timezone.utc)
        if lag > _MAX_AGE or lag < -_FUTURE_TOLERANCE:
            raise ValueError("Recibo fictício fora da janela de reconciliação")

        # The original cost intent is always resolved within the one clinic;
        # no patient ID, phone, clinical content or actual provider message ID
        # is accepted or returned. Verification precedes ANY ledger write.
        if data["status"] == "accepted":
            outcome = self._ledger.settle(
                clinic_id=self._clinic, intent_id=data["operation_id"],
                actual_brl=data["actual_brl"], authenticated_receipt=True)
        elif data["status"] == "failed_before_send":
            outcome = self._ledger.release(
                clinic_id=self._clinic, intent_id=data["operation_id"],
                provider_confirmed_not_sent=True)
        else:
            outcome = self._ledger.hold_uncertain(
                clinic_id=self._clinic, intent_id=data["operation_id"])

        return {
            "simulated_provider_state": data["status"],
            "ledger_state": outcome["state"],
            "idempotent": outcome.get("idempotent", False),
            "human_review_required": (
                outcome["state"] == "review_required" or
                outcome.get("human_review_required", False)),
            "internal_cost_over_monthly_cap": outcome.get("over_monthly_cap", False),
            "mock_signature_verified": True,
            "real_provider_authenticated": False,
            "google_events_written": 0,
            "messages_sent_here": 0,
            "patients_billed_here": 0,
            "production_authorized": False,
            "simulation_only": True,
        }
