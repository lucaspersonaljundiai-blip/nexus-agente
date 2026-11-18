"""Pure second-click verification for the isolated NEXUS V6 WhatsApp pilot.

The first selection and the confirmation are distinct Meta messages. This
module has no network, database, provider credentials, or booking side effects.
The private host MUST load the exact SELECTED offer from PostgreSQL, persist
the confirmation atomically before ACK, and independently authorize Calendar.
"""
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib
import hmac
import re

from nexus_integrado.nexus_adaptacao.channel_presentation import (
    MenuChoice, plan_interactive_menu,
)
from .v6_reused_menus import V6Offer, _valid, offer_expiry_token_value
from .v8_solo_medical_approval import is_v8_run
from .v6_whatsapp_choice_intake import (
    inspect_v6_choice, V6VerifiedChoice, V6IntakeRejected,
)

_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class V6SecondClick:
    run_id: str
    clinic_id: str
    sender_digest: str
    offer_ref: str
    slot_id: str
    selection_event_digest: str
    confirmation_event_digest: str
    # An authenticated second click is NOT sufficient for a Google WRITE.
    requires_professional_authority: bool = True


def _check(offer, selected_slot, selection_event_digest, digest_key, now):
    _valid(offer, digest_key)
    if (type(selected_slot) is not str
            or selected_slot not in [slot for slot, _ in offer.options]
            or type(selection_event_digest) is not str
            or not _DIGEST.fullmatch(selection_event_digest)
            or type(now) is not datetime or now.tzinfo is None
            or now.utcoffset() is None or not now < offer.expires_at):
        raise V6IntakeRejected("V6 confirmation unavailable")


def confirmation_choice_id(offer: V6Offer, selected_slot: str,
                           selection_event_digest: str, *,
                           digest_key: bytes, now: datetime) -> str:
    """Derive a second-click token bound to the persisted first-click event."""
    _check(offer, selected_slot, selection_event_digest, digest_key, now)
    parts = ("v6_confirm_choice", offer.run_id, offer.clinic_id,
             offer.sender_digest, offer.offer_ref, selected_slot,
             selection_event_digest, offer_expiry_token_value(offer))
    message = "\0".join(parts).encode("utf-8")
    return "NXS6." + hmac.new(digest_key, message, hashlib.sha256).hexdigest()


def build_confirmation_menu(offer: V6Offer, selected_slot: str,
                            selection_event_digest: str, *,
                            digest_key: bytes, now: datetime):
    """Prepare, but do not send, a one-choice explicit confirmation button."""
    token = confirmation_choice_id(
        offer, selected_slot, selection_event_digest,
        digest_key=digest_key, now=now)
    # The confirmation must display the *persisted* slot's actual ISO
    # timestamp. Never use a caller-supplied display label or infer a time.
    try:
        raw_time = next(label for slot, label in offer.options
                        if slot == selected_slot)
        parsed = datetime.fromisoformat(raw_time)
        if (parsed.tzinfo is None or parsed.utcoffset() is None
                or parsed.microsecond
                or parsed.utcoffset().total_seconds() % 60):
            raise ValueError("Invalid persisted slot time")
        brasilia = parsed.astimezone(ZoneInfo("America/Sao_Paulo"))
        # Some already-issued offers contain second-precision slot starts.
        # Display the seconds rather than silently changing the appointment
        # time, while keeping minute-precision offers clean.
        fmt = "%d/%m/%Y %H:%M:%S" if brasilia.second else "%d/%m/%Y %H:%M"
        shown = brasilia.strftime(fmt)
    except (ValueError, TypeError, StopIteration, OverflowError):
        raise V6IntakeRejected("V6 confirmation unavailable") from None
    if is_v8_run(offer.run_id):
        return plan_interactive_menu(
            f"Horário escolhido\n{brasilia:%d/%m/%Y às %H:%M} (horário de Brasília).",
            (MenuChoice(token, "Confirmar horário"),))
    return plan_interactive_menu(
        f"Confirme: {shown} (horário de Brasília). Ainda não foi agendado.",
        (MenuChoice(token, "Confirmar horario"),))


def verify_second_click(raw, signature, *, offer, selected_slot,
                        selection_event_digest, now, app_secret,
                        clinic_phone_ids, clinic_id,
                        test_phone_number_id, allowed_sender,
                        digest_key, enabled=False):
    """Verify signed Meta reply against current durable SELECTED state."""
    try:
        if enabled is not True or type(offer) is not V6Offer:
            raise ValueError("Second click disabled")
        expected = confirmation_choice_id(
            offer, selected_slot, selection_event_digest,
            digest_key=digest_key, now=now)
        received = inspect_v6_choice(
            raw, signature, app_secret=app_secret,
            clinic_phone_ids=clinic_phone_ids, clinic_id=clinic_id,
            test_phone_number_id=test_phone_number_id,
            allowed_sender=allowed_sender, digest_key=digest_key,
            enabled=True)
        if (type(received) is not V6VerifiedChoice
                or received.clinic_id != offer.clinic_id
                or not hmac.compare_digest(received.sender_digest,
                                           offer.sender_digest)
                or not hmac.compare_digest(received.choice_id, expected)
                or hmac.compare_digest(received.event_digest,
                                       selection_event_digest)):
            raise ValueError("Unmatched second click")
        return V6SecondClick(
            offer.run_id, offer.clinic_id, offer.sender_digest,
            offer.offer_ref, selected_slot, selection_event_digest,
            received.event_digest)
    except Exception:
        raise V6IntakeRejected("V6 confirmation unavailable") from None
