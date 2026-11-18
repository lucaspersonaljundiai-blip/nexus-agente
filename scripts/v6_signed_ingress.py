"""Signed Meta V6 pilot intake, transactionally handed to private offer store.

No HTTP route, ACK, message send, OAuth, Google event or booking execution.
Trusted host must bind store to an authenticated isolated test-run/sender and
inject current Meta app secret and HMAC key. All provider effects disabled.
"""
from .v6_existing_whatsapp_choice_bridge import verify_first_click
from .v6_whatsapp_confirmation import verify_second_click
from .v6_pg_offer_store import V6PgOfferStore


class V6SignedIngress:
    def __init__(self, *, offers, app_secret, clinic_phone_ids,
                 test_phone_number_id, allowed_sender, digest_key,
                 enabled=False):
        if (type(offers) is not V6PgOfferStore
                or type(app_secret) is not bytes or len(app_secret) < 32
                or type(digest_key) is not bytes or len(digest_key) < 32
                or type(test_phone_number_id) is not str
                or not test_phone_number_id.isdecimal()
                or type(allowed_sender) is not str
                or type(clinic_phone_ids) is not dict
                or clinic_phone_ids != {offers._binding[1]: test_phone_number_id}
                or type(enabled) is not bool):
            raise PermissionError("Trusted V6 signed ingress required")
        self._offers = offers
        self._secret = app_secret
        self._clinic_phone_ids = clinic_phone_ids
        self._test_phone_number_id = test_phone_number_id
        self._sender = allowed_sender
        self._key = digest_key
        self._enabled = enabled

    def receive(self, raw, signature, *, offer_ref, now):
        """Return durable action only; host decides HTTP ACK independently.

        Do not acknowledge receipt until the transaction has committed.
        A first click cannot authorize a booking or Google CREATE.
        """
        if self._enabled is not True:
            return "DENIED"
        try:
            snapshot = self._offers.current(offer_ref)
            if snapshot is None:
                return "DENIED"
            common = dict(
                now=now, app_secret=self._secret,
                clinic_phone_ids=self._clinic_phone_ids,
                clinic_id=snapshot.offer.clinic_id,
                test_phone_number_id=self._test_phone_number_id,
                allowed_sender=self._sender, digest_key=self._key,
                enabled=True,
            )
            if snapshot.state == "OFFERED":
                click = verify_first_click(
                    raw, signature, offer=snapshot.offer, **common)
                return self._offers.record_selection(click)
            if snapshot.state in ("SELECTED", "CONFIRMED"):
                # Meta can redeliver the first-click webhook after it has
                # already been committed (even after the second click). First
                # recognize that exact event as an idempotent replay; only a
                # distinct, valid confirmation token may advance the state.
                try:
                    first = verify_first_click(
                        raw, signature, offer=snapshot.offer, **common)
                    replay = self._offers.record_selection(first)
                    if replay in ("SELECTION_REPLAY", "SELECTED"):
                        return replay
                except Exception:
                    pass
                click = verify_second_click(
                    raw, signature, offer=snapshot.offer,
                    selected_slot=snapshot.selected_slot,
                    selection_event_digest=snapshot.selection_event_digest,
                    **common)
                return self._offers.record_confirmation(click)
        except Exception:
            pass
        return "DENIED"
