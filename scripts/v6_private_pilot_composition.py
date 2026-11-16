"""Trusted private V6 TEST composition; no public WSGI/route or auto-start.

The host constructs provider-bound objects ONLY after verified operator,
professional, Meta and Google enrollment. The composition joins the exact
durable PostgreSQL-backed offer store, signed WhatsApp ingress, real-time
run controller and Calendar executor. It cannot read environment variables,
create credentials, migrate tables, deliver messages or schedule itself.
"""
from .v6_private_run_controller import V6RunController
from .v6_pg_offer_store import V6PgOfferStore
from .v6_signed_ingress import V6SignedIngress
from .v6_private_confirmed_executor import V6ConfirmedPrivateExecutor
from .v6_private_receipt_reconciliation import V6ExpiredReceiptReconciler
from .v6_private_meta_menu_sender import V6PrivateMenuSender
from .v6_reused_menus import V6Offer
from .v6_independent_booking import Outcome


class V6PrivatePilotComposition:
    def __init__(self, *, run_controller, offer_store, ingress,
                 executor, reconciler=None, menu_sender=None,
                 enabled=False):
        if (type(enabled) is not bool
                or type(run_controller) is not V6RunController
                or type(offer_store) is not V6PgOfferStore
                or type(ingress) is not V6SignedIngress
                or type(executor) is not V6ConfirmedPrivateExecutor
                or (menu_sender is not None and
                    type(menu_sender) is not V6PrivateMenuSender)
                or (reconciler is not None and
                    type(reconciler) is not V6ExpiredReceiptReconciler)
                or ingress._offers is not offer_store
                or executor._offers is not offer_store
                or executor._ledger._binding[:2] != offer_store._binding[:2]
                or run_controller._binding[:2] != offer_store._binding[:2]
                or run_controller._binding[2] != executor._ledger._binding[2]
                or (menu_sender is not None and (
                    menu_sender._offers is not offer_store
                    or menu_sender._outbox._binding != offer_store._binding
                    or menu_sender._recipient != ingress._sender
                    or menu_sender._key != ingress._key
                    or menu_sender._meta._phone !=
                        ingress._test_phone_number_id))
                or (reconciler is not None and (
                    reconciler._ledger is not executor._ledger
                    or reconciler._offer_ref != executor._offer_ref))
                or (enabled and (
                    ingress._enabled is not True
                    or executor._enabled is not True
                    or (menu_sender is not None
                        and menu_sender._enabled is not True)))):
            raise PermissionError("Untrusted or unbound V6 private composition")
        self._run = run_controller
        self._offers = offer_store
        self._ingress = ingress
        self._executor = executor
        self._reconciler = reconciler
        self._menu_sender = menu_sender
        self._enabled = enabled

    def start_once(self):
        # Called only by an authenticated private operator, never Meta.
        return self._run.start_once() if self._enabled else "DENIED"

    def issue_offer_once(self, offer, *, digest_key,
                         fresh_availability_approval):
        if not self._enabled or type(offer) is not V6Offer:
            return "DENIED"
        return self._offers.issue_once(
            offer, digest_key=digest_key,
            fresh_availability_approval=fresh_availability_approval)

    def send_slots_once(self, offer_ref):
        # Separate private, authenticated worker only, never the webhook.
        # Caller must have persisted an approved offer before any Meta POST.
        return (self._menu_sender.send_slots_once(offer_ref)
                if self._enabled and self._menu_sender is not None
                else "DENIED")

    def send_confirmation_once(self, offer_ref):
        # Only after first signed Meta click has been committed.
        return (self._menu_sender.send_confirmation_once(offer_ref)
                if self._enabled and self._menu_sender is not None
                else "DENIED")

    def receive_click(self, raw, signature, *, offer_ref, now):
        # Caller must commit before acknowledging HTTP. This never writes to
        # Calendar, even for a valid second confirmation.
        return (self._ingress.receive(
            raw, signature, offer_ref=offer_ref, now=now)
            if self._enabled else "DENIED")

    def process_confirmed_once(self):
        # Must be scheduled by an authorized *private* worker; never invoked
        # directly by a public webhook or unauthenticated patient input.
        return (self._executor.run_once()
                if self._enabled else Outcome.DENIED)

    def send_booking_receipt_once(self, offer_ref):
        """Explicit private step; independently gated by persisted receipt."""
        return (self._menu_sender.send_booking_receipt_once(offer_ref)
                if self._enabled and self._menu_sender is not None
                else "DENIED")

    def hold_once(self):
        # Fail-closed for subsequent writes; pending remote effects remain
        # in PostgreSQL and need reconciliation, not blind retries.
        return self._run.hold_once() if self._enabled else "DENIED"

    def reconcile_held_once(self):
        # Private operator only. GET + verified PostgreSQL receipt; never
        # retries a Google CREATE, reopens the run or accepts a webhook.
        if not self._enabled or self._reconciler is None:
            return "DENIED"
        return self._reconciler.reconcile_once()

