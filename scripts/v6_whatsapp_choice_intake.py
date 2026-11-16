"""V6 independent TEST WhatsApp choice intake (no network, no DB side effects).

Verifies the original Meta HMAC signature using the existing NEXUS envelope
inspector. Only the approved single sender, test phone number, and a
server-validated interactive V6 choice may be accepted. The returned digest
can be used with an injected private PostgreSQL idempotent inbox; it is NOT a
booking, consent grant, provider receipt, or authorization for CREATE.

No secrets, phone numbers, message bodies or patient identifiers are logged.
"""
from dataclasses import dataclass
import hashlib
import hmac
import json
import re

from nexus_integrado.nexus_adaptacao.integration_envelope import (
    inspect_signed_webhook, _reject_duplicate_json_fields,
)

_MESSAGE_ID = re.compile(r"[A-Za-z0-9._:+/=-]{5,240}\Z")
_CHOICE_ID = re.compile(r"NXS6\.[0-9a-f]{64}\Z")


class V6IntakeRejected(PermissionError):
    """Sanitized denial; never expose raw message or sender."""


@dataclass(frozen=True)
class V6VerifiedChoice:
    clinic_id: str
    event_digest: str
    sender_digest: str
    choice_id: str


def inspect_v6_choice(raw, signature, *, app_secret, clinic_phone_ids,
                      clinic_id, test_phone_number_id, allowed_sender,
                      digest_key, enabled=False):
    """Return a verified V6 choice; require a private durable claim before ACK.

    Calling this function does not send an ACK to Meta and does not write any
    database row. It cannot be invoked to generate a booking on its own.
    """
    try:
        if (enabled is not True
                or type(app_secret) is not bytes or len(app_secret) < 32
                or type(digest_key) is not bytes or len(digest_key) < 32
                or type(clinic_id) is not str or not clinic_id
                or type(test_phone_number_id) is not str
                or not test_phone_number_id.isdecimal()
                or type(allowed_sender) is not str
                or not re.fullmatch(r"[0-9]{10,15}", allowed_sender)
                or type(clinic_phone_ids) is not dict
                or clinic_phone_ids != {clinic_id: test_phone_number_id}):
            raise ValueError("Trusted V6 Meta configuration required")

        verified = inspect_signed_webhook(
            raw, signature, app_secret=app_secret,
            clinic_phone_ids=clinic_phone_ids)
        if verified["clinic_id"] != clinic_id or verified["item_count"] != 1:
            raise ValueError("Wrong V6 clinic or batch")

        payload = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
        entries = payload["entry"]
        if len(entries) != 1 or len(entries[0]["changes"]) != 1:
            raise ValueError("Only one Meta change")
        value = entries[0]["changes"][0]["value"]
        if value["metadata"]["phone_number_id"] != test_phone_number_id:
            raise ValueError("Wrong test number")
        if value.get("statuses") or len(value.get("messages", [])) != 1:
            raise ValueError("Only one interactive choice")
        event = value["messages"][0]
        if event.get("from") != allowed_sender:
            raise ValueError("Sender not enrolled")
        if event.get("type") != "interactive":
            raise ValueError("Only interactive V6 booking choice")
        message_ref = event.get("id")
        if type(message_ref) is not str or not _MESSAGE_ID.fullmatch(message_ref):
            raise ValueError("Invalid provider message ID")
        interaction = event.get("interactive")
        if type(interaction) is not dict:
            raise ValueError("Missing interaction")
        kind = interaction.get("type")
        if kind not in ("list_reply", "button_reply"):
            raise ValueError("Unapproved interaction type")
        other = "button_reply" if kind == "list_reply" else "list_reply"
        if other in interaction or type(interaction.get(kind)) is not dict:
            raise ValueError("Mixed interaction")
        choice = interaction[kind].get("id")
        if type(choice) is not str or not _CHOICE_ID.fullmatch(choice):
            raise ValueError("Unapproved V6 choice")

        def digest(label, value):
            return hmac.new(digest_key,
                (label + "\0" + clinic_id + "\0" + value).encode("utf-8"),
                hashlib.sha256).hexdigest()

        return V6VerifiedChoice(
            clinic_id, digest("event", message_ref),
            digest("sender", allowed_sender), choice)
    except Exception:
        raise V6IntakeRejected("V6 WhatsApp choice unavailable") from None
