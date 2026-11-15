"""Compose existing NEXUS WhatsApp signature and menu validators for V6.

The private host MUST load a current V6Offer by authenticated clinic and
sender digest from PostgreSQL. This is deliberately only the first click:
a durable second confirmation, explicit consent and provider authority are
required before the booking executor may do any Google WRITE.

No HTTP, database, credential lookup, acknowledgement, or message send.
"""
from dataclasses import dataclass
import hmac

from .v6_reused_menus import V6Offer, resolve_v6_slot_choice
from .v6_whatsapp_choice_intake import (
    inspect_v6_choice, V6VerifiedChoice, V6IntakeRejected,
)


@dataclass(frozen=True)
class V6SelectedSlot:
    run_id: str
    clinic_id: str
    sender_digest: str
    event_digest: str
    offer_ref: str
    slot_id: str
    requires_second_click: bool = True


def verify_first_click(raw, signature, *, offer, now, app_secret,
                       clinic_phone_ids, clinic_id,
                       test_phone_number_id, allowed_sender,
                       digest_key, enabled=False):
    """Validate a signed Meta first-click against a persisted offer.

    A returned result is an instruction to persist the selected state, not
    proof of consent or a booking. The host must deduplicate event_digest
    and commit the selection before acknowledging the webhook.
    """
    try:
        if enabled is not True or type(offer) is not V6Offer:
            raise ValueError("V6 offer disabled")
        received = inspect_v6_choice(
            raw, signature, app_secret=app_secret,
            clinic_phone_ids=clinic_phone_ids, clinic_id=clinic_id,
            test_phone_number_id=test_phone_number_id,
            allowed_sender=allowed_sender, digest_key=digest_key,
            enabled=True,
        )
        if (type(received) is not V6VerifiedChoice
                or offer.clinic_id != received.clinic_id
                or not hmac.compare_digest(offer.sender_digest,
                                           received.sender_digest)):
            raise ValueError("Unmatched signed V6 sender")
        slot = resolve_v6_slot_choice(
            offer, received.choice_id, digest_key=digest_key, now=now)
        return V6SelectedSlot(
            offer.run_id, offer.clinic_id, received.sender_digest,
            received.event_digest, offer.offer_ref, slot,
        )
    except Exception:
        raise V6IntakeRejected("V6 selection unavailable") from None
