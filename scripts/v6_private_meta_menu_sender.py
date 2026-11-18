"""Private V6 one-attempt sender for the approved solo Meta test phone.

Completes the otherwise pure NIA menu -> official Meta payload boundary.
It NEVER runs on an inbound webhook. Its private operator must explicitly
enable it, own the current run/sender/offer, and inject authorized Meta
credentials. ATTEMPTED is durably committed BEFORE a single Meta POST.
Unknown outcomes, 403, crashes and receipt failures NEVER authorize resend.
"""
import hashlib
import hmac
import json
from datetime import datetime, timedelta

from .v6_pg_offer_store import V6PgOfferStore
from .v6_pg_meta_outbox import V6PgMetaOutbox
from .v6_meta_test_transport import (
    V6MetaTestTransport, V6MetaSendResult, booking_receipt_payload,
)
from .v6_meta_outbound_payload import build_v6_meta_button_payload, build_v8_meta_slot_list
from .v6_reused_menus import build_v6_slot_menu
from .v6_whatsapp_confirmation import build_confirmation_menu


class V6PrivateMenuSender:
    def __init__(self, *, offers, outbox, meta, digest_key,
                 allowed_recipient, clock, operator_authority,
                 enabled=False):
        if (type(offers) is not V6PgOfferStore
                or type(outbox) is not V6PgMetaOutbox
                or type(meta) is not V6MetaTestTransport
                or offers._binding != outbox._binding
                or type(digest_key) is not bytes or len(digest_key) < 32
                or outbox._key != digest_key
                or type(allowed_recipient) is not str
                or meta._recipient != allowed_recipient
                or not callable(clock) or not callable(operator_authority)
                or type(enabled) is not bool
                or enabled and (
                    outbox._enabled is not True
                    or meta._enabled is not True)):
            raise PermissionError("Private V6 Meta menu sender unavailable")
        self._offers = offers
        self._outbox = outbox
        self._meta = meta
        self._key = digest_key
        self._recipient = allowed_recipient
        self._clock = clock
        self._authority = operator_authority
        self._enabled = enabled
        self._confirmation_context = None

    def bind_confirmation_context(self, callback):
        """Private composition only, before START; cannot replace a bound context."""
        if not callable(callback) or self._confirmation_context is not None:
            raise PermissionError('Confirmation context already bound or unavailable')
        self._confirmation_context = callback

    def _send(self, offer_ref, kind):
        if self._enabled is not True or kind not in ("SLOT", "CONFIRM", "RECEIPT"):
            return "DENIED"
        claimed = False
        try:
            current = (self._offers.confirmed_for_receipt(offer_ref)
                       if kind == "RECEIPT" else self._offers.current(offer_ref))
            if current is None:
                return "DENIED"
            now = self._clock()
            if (type(now) is not datetime
                    or now.tzinfo is None or now.utcoffset() is None
                    or (kind != "RECEIPT" and now + timedelta(seconds=30) >=
                        current.offer.expires_at)
                    or self._authority(
                        self._outbox._binding, current, kind) is not True):
                return "DENIED"
            if kind == "SLOT":
                if current.state != "OFFERED":
                    return "DENIED"
                draft = build_v6_slot_menu(
                    current.offer, digest_key=self._key)
                proof = ""
            elif kind == "CONFIRM":
                if (current.state != "SELECTED"
                        or not current.selected_slot
                        or not current.selection_event_digest):
                    return "DENIED"
                draft = build_confirmation_menu(
                    current.offer, current.selected_slot,
                    current.selection_event_digest,
                    digest_key=self._key, now=now)
                if self._confirmation_context is not None:
                    context = self._confirmation_context(current)
                    if (type(context) is not str or not 1 <= len(context) <= 500
                            or any(ord(c) < 32 and c not in '\n\t' for c in context)):
                        return 'DENIED'
                    # Buttons remain bound to the original selected offer.
                    # The complete summary is hashed and claimed below.
                    draft = dict(draft, body=context+'\n'+draft['body'])
                proof = current.selection_event_digest
            else:
                if (current.state != "CONFIRMED"
                        or not current.confirmation_event_digest):
                    return "DENIED"
                selected = [label for slot, label in current.offer.options
                            if slot == current.selected_slot]
                if len(selected) != 1:
                    return "DENIED"
                payload = booking_receipt_payload(
                    datetime.fromisoformat(selected[0]), recipient=self._recipient)
                proof = current.confirmation_event_digest
            if kind != "RECEIPT":
                builder = build_v8_meta_slot_list if draft['kind'] == 'list' and kind == 'SLOT' else build_v6_meta_button_payload
                payload = builder(
                    draft, recipient=self._recipient,
                    allowed_recipient=self._recipient)
            # HMAC stable identity: distinct selected event => distinct phase
            # identity, but database UNIQUE(offer,kind) forbids duplicate POST.
            digest = hmac.new(self._key, (
                "v6-meta-menu-ref\0" +
                "\0".join((*self._outbox._binding,
                             offer_ref, kind, proof))).encode(),
                hashlib.sha256).hexdigest()
            ref = "v6msg-" + digest
            payload_digest = hmac.new(
                self._key, b"v6-meta-menu-body\0" +
                json.dumps(payload, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=True).encode("ascii"),
                hashlib.sha256).hexdigest()
            state = self._outbox.claim_once(
                offer_ref=offer_ref, message_ref=ref,
                menu_kind=kind, payload_digest=payload_digest)
            if state != "CLAIMED":
                return ("ALREADY_ATTEMPTED" if state == "ALREADY_ATTEMPTED"
                        else "DENIED")
            claimed = True
            attempted = [False]
            def bounded_provider_send():
                # This callback runs INSIDE the PostgreSQL run-row lock.
                # An operator STOP/consent revocation cannot commit between
                # the final database check and the bounded provider POST.
                attempted[0] = True
                try:
                    if kind == 'RECEIPT':
                        return self._meta.send_receipt_once(payload)
                    if kind == 'SLOT' and payload['interactive']['type'] == 'list':
                        return self._meta.send_slot_list_once(payload)
                    return self._meta.send_once(payload)
                except Exception:
                    return V6MetaSendResult("UNKNOWN")
            response = self._outbox.send_under_fence_once(
                offer_ref=offer_ref, message_ref=ref, menu_kind=kind,
                payload_digest=payload_digest,
                operator_authority=lambda: self._authority(
                    self._outbox._binding, current, kind) is True,
                send=bounded_provider_send)
            if response is None and not attempted[0]:
                # No send began. The claim is still consumed and non-retryable.
                self._outbox.complete_once(
                    message_ref=ref, outcome="REJECTED")
                return "DENIED_NO_RETRY"
            if response is None:
                # A transport or commit may have been uncertain after POST.
                response = V6MetaSendResult("UNKNOWN")
            if type(response) is not V6MetaSendResult:
                response = V6MetaSendResult("UNKNOWN")
            if response.state not in ("ACCEPTED", "REJECTED", "UNKNOWN"):
                response = V6MetaSendResult("UNKNOWN")
            committed = self._outbox.complete_once(
                message_ref=ref, outcome=response.state,
                provider_message_id=response.provider_id)
            if committed != "RECORDED":
                return "UNKNOWN_NO_RETRY"
            return ("ACCEPTED_BY_META" if response.state == "ACCEPTED"
                    else "REJECTED_NO_RETRY" if response.state == "REJECTED"
                    else "UNKNOWN_NO_RETRY")
        except Exception:
            # Once the attempt was durably committed, even a local failure
            # must never be reported as an unattempted send or retried.
            return "UNKNOWN_NO_RETRY" if claimed else "DENIED"

    def send_slots_once(self, offer_ref):
        """First-click options ONLY; never a Google booking/confirmation."""
        return self._send(offer_ref, "SLOT")

    def send_confirmation_once(self, offer_ref):
        """Second-click confirmation prompt ONLY; no Calendar effects."""
        return self._send(offer_ref, "CONFIRM")

    def send_booking_receipt_once(self, offer_ref):
        """Final patient notification ONLY after the outbox verifies booking."""
        return self._send(offer_ref, "RECEIPT")
