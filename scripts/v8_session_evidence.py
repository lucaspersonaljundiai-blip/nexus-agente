"""Reauthenticate persisted V8 booking evidence without any provider operation.

The owner callback separately checks the fresh session and global booking claim
under its admission lock. This function proves that the exact selected request
has two distinct signed patient actions and an explicit signed professional-test
action, each responding to its canonical ACCEPTED prompt. An old offer may have
expired after timely patient confirmation; the separate professional deadline
must still be current. No raw envelope, signature, token or exception escapes.
"""
from copy import deepcopy
from datetime import timedelta
import hmac

from .v8_session_flow import approval_is_current, direct_booking, direct_digest, instant
from .v8_session_protocol import build_message, inspect_incoming, verify_action, _PROMPT_SKEW
from .v8_session_presentation import resolve_presentation
from .v8_session_store import _presentations_for_messages


_STEPS = (
    ("selection_event_digest", "offer", "OFFERED", "PATIENT", "SELECT"),
    ("confirmation_event_digest", "patient_review", "SELECTED", "PATIENT", "CONFIRM"),
    ("professional_event_digest", "professional_review", "AWAITING_PROFESSIONAL", "PROFESSIONAL_TEST", "APPROVE"),
)
_MESSAGE_FIELDS = ("message_key", "session_revision", "generation", "phase", "payload", "actions",
                   "expires_at", "state", "provider_id", "attempted_at")


def _plan(snapshot, kind, phase, digest_key, *, presentation=None):
    """Only the semantic state that existed before this particular action."""
    prior = deepcopy(snapshot)
    prior["phase"] = phase
    state = snapshot["state"]
    prior["state"] = {name: deepcopy(state[name]) for name in ("options", "offer_expires_at")}
    if kind != "offer":
        prior["state"].update(selected_slot=state["selected_slot"], selection_event_digest=state["selection_event_digest"])
    if kind == "professional_review":
        prior["state"].update(confirmation_event_digest=state["confirmation_event_digest"],
                              professional_expires_at=state["professional_expires_at"])
    recipient = snapshot["professional_sender"] if kind == "professional_review" else snapshot["patient_sender"]
    return build_message(prior, kind, digest_key, recipient, presentation=presentation)


def verify_booking_evidence(store, snapshot, *, app_secret, digest_key, now):
    """Return bool only; SELECT three signed inbox events and three receipts.

    ``inspect_incoming`` verifies signatures/identities against the actual current
    time (including its 24-hour age limit). ``verify_action`` uses a historical
    instant so a timely SELECT/CONFIRM remains evidence after the offer TTL.
    Meta timestamps have second precision, while the stored attempted_at may
    have microseconds. Preserve that receipt exactly and use the original
    protocol's bounded prompt skew; never round or rewrite the stored receipt.
    The signed professional action does not extend its own current deadline.
    Nondecreasing timestamps allow distinct WhatsApp events in the same second.
    """
    try:
        now = instant(now)
        if not approval_is_current(snapshot, now=now):
            return False
        state, session_id = snapshot["state"], snapshot["session_id"]
        # Direct booking (owner option A): the professional slot holds a derived marker, never an
        # event, so only the two signed patient actions and their two receipts are re-verified.
        direct = (direct_booking(snapshot)
                  and state["professional_event_digest"] == direct_digest(state["confirmation_event_digest"]))
        steps = _STEPS[:2] if direct else _STEPS
        n = len(steps)
        proof_ids = [state[name] for name, *_ in steps]
        if len(set(proof_ids)) != n or len({state[name] for name, *_ in _STEPS}) != 3:
            return False
        plans = [_plan(snapshot, kind, phase, digest_key) for _, kind, phase, _, _ in steps]
        keys = [plan["message_key"] for plan in plans]
        if len(set(keys)) != n:
            return False

        # One owner transaction, no I/O outside PostgreSQL and no transaction
        # held across a provider request. PKs and the exact bounded WHERE clause
        # bind every returned envelope and receipt to this session.
        with store.owner_transaction() as cur:
            cur.execute("SELECT event_digest,raw,signature FROM nexus_v7_test.v8_session_inbox "
                        "WHERE session_id=%s AND event_digest=ANY(%s)", (session_id, proof_ids))
            inbox_rows = cur.fetchall()
            cur.execute("SELECT message_key,session_revision,generation,phase,payload_json,actions_json,"
                        "expires_at,state,provider_id,attempted_at FROM nexus_v7_test.v8_session_outbox "
                        "WHERE session_id=%s AND message_key=ANY(%s)", (session_id, keys))
            message_rows = cur.fetchall()
            if (len(message_rows) != n
                    or any(len(row) != len(_MESSAGE_FIELDS) for row in message_rows)):
                return False
            messages = {row[0]: dict(zip(_MESSAGE_FIELDS, row)) for row in message_rows}
            if set(messages) != set(keys):
                return False
            _presentations_for_messages(cur, session_id, list(messages.values()))
        if (len(inbox_rows) != n or len(message_rows) != n
                or any(len(row) != 3 for row in inbox_rows)
                or any(len(row) != len(_MESSAGE_FIELDS) for row in message_rows)):
            return False
        inbox = {row[0]: (row[1], row[2]) for row in inbox_rows}
        if set(inbox) != set(proof_ids) or set(messages) != set(keys):
            return False

        beginning, deadline = instant(snapshot["confirmed_at"]), instant(snapshot["expires_at"])
        previous = beginning
        event_ids, prompt_ids = set(), set()
        for (proof_field, kind, phase, role, action_name), plan in zip(steps, plans):
            receipt = messages[plan["message_key"]]
            presentation = resolve_presentation(receipt, session_id=session_id, digest_key=digest_key)
            plan = _plan(snapshot, kind, phase, digest_key, presentation=presentation)
            if (receipt["state"] != "ACCEPTED" or receipt["generation"] != snapshot["generation"]
                    or receipt["phase"] != phase or type(receipt["session_revision"]) is not int
                    or not 0 <= receipt["session_revision"] <= snapshot["revision"]
                    or receipt["payload"] != plan["payload"] or receipt["actions"] != plan["actions"]
                    or instant(receipt["expires_at"]) != instant(plan["expires_at"])):
                return False
            sent = instant(receipt["attempted_at"])
            if not previous <= sent <= now:
                return False
            raw, signature = inbox[state[proof_field]]
            if type(raw) not in (bytes, memoryview) or not 0 < len(raw) <= 32768:
                return False
            sender = snapshot["professional_sender"] if role == "PROFESSIONAL_TEST" else snapshot["patient_sender"]
            event = inspect_incoming(bytes(raw), signature, app_secret=app_secret, digest_key=digest_key,
                clinic_id=snapshot["clinic_id"], phone_id=snapshot["phone_id"], sender=sender, now=now)
            timestamp = instant(event["timestamp"])
            if (event["kind"] != "ACTION" or not hmac.compare_digest(event["event_digest"], state[proof_field])
                    or event["sender_digest"] != snapshot["sender_digest"]
                    or not beginning <= previous <= timestamp <= now < deadline
                    or timestamp < sent - _PROMPT_SKEW
                    or now - timestamp >= timedelta(hours=24)
                    or event["provider_event_id"] in event_ids or receipt["provider_id"] in prompt_ids):
                return False
            matches = [action for action in plan["actions"] if
                       (action["role"], action["action"], action["choice"])
                       == (role, action_name, state["selected_slot"])]
            if len(matches) != 1:
                return False
            verified = verify_action(event, matches[0], digest_key=digest_key, now=max(timestamp, sent),
                prompt_id=receipt["provider_id"], prompt_sent_at=sent,
                self_review_approved=snapshot["self_review_approved"])
            if ((verified["session_id"], verified["generation"], verified["binding_hash"],
                 verified["role"], verified["action"], verified["choice"])
                    != (session_id, snapshot["generation"], snapshot["binding_hash"], role, action_name, state["selected_slot"])):
                return False
            event_ids.add(event["provider_event_id"])
            prompt_ids.add(receipt["provider_id"])
            previous = timestamp
        return True
    except Exception:
        return False
