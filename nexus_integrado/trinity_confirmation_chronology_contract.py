"""Offline chronology predicate; not a transport or identity authenticator.

All timestamps must be supplied by a trusted producer. This check alone never
permits booking, Calendar writes or patient notifications.
"""
from datetime import datetime, timezone


def _utc(value):
    if type(value) is not datetime or value.tzinfo is None:
        raise ValueError('trusted timezone-aware timestamp required')
    result = value.astimezone(timezone.utc)
    if result.utcoffset().total_seconds() != 0:
        raise ValueError('invalid UTC timestamp')
    return result


def check_confirmation_chronology(*, offer_issued_at, offer_expires_at,
                                  event_timestamp, received_at):
    """Fail closed on pre-offer, expired, future, or reordered confirmation.

    Source authenticity and client clock accuracy are external prerequisites;
    this predicate assumes all inputs are independently verified by server.
    """
    issued, expires, event, received = map(_utc, (
        offer_issued_at, offer_expires_at, event_timestamp, received_at))
    if not issued < expires:
        raise ValueError('invalid offer window')
    if event < issued:
        raise ValueError('event occurred before offer issuance')
    if event >= expires or received >= expires:
        raise ValueError('expired offer')
    if received < event:
        raise ValueError('receipt predates event')
    return None
