"""Offline review oracle for out-of-order NEXUS fictional service selections.

Not a live handler, authorization check, identity proof, or PG transaction.
All inputs require independently trusted custody; this module cannot prove it.
It deliberately NEVER returns permission to issue an offer or Google WRITE.
"""
from dataclasses import dataclass, replace


def _opaque(value):
    return (type(value) is str and 1 <= len(value) <= 250
            and all(33 <= ord(c) <= 126 for c in value))


@dataclass(frozen=True)
class SelectionHead:
    clinic_id: str
    channel_ref: str
    contact_ref: str
    request_ref: str
    menu_ref: str
    revision: int
    menu_base_revision: int = 0  # immutable revision at issuance
    state: str = "open"  # open | tentative | ambiguous
    ingress_ref: str | None = None
    service_ref: str | None = None


@dataclass(frozen=True)
class SelectionIntent:
    clinic_id: str
    channel_ref: str
    contact_ref: str
    request_ref: str
    menu_ref: str
    expected_revision: int
    ingress_ref: str
    service_ref: str


def _validate(head, intent):
    if type(head) is not SelectionHead or type(intent) is not SelectionIntent:
        raise ValueError("typed, server-sourced snapshots required")
    fields = ("clinic_id", "channel_ref", "contact_ref", "request_ref", "menu_ref")
    for field in fields:
        if not _opaque(getattr(head, field)) or not _opaque(getattr(intent, field)):
            raise ValueError("malformed binding")
        if getattr(head, field) != getattr(intent, field):
            raise ValueError("different binding or challenge")
    if not _opaque(intent.ingress_ref) or not _opaque(intent.service_ref):
        raise ValueError("malformed selection")
    if type(head.revision) is not int or head.revision < 0:
        raise ValueError("invalid head revision")
    if type(head.menu_base_revision) is not int or head.menu_base_revision < 0 or head.menu_base_revision > head.revision:\n        raise ValueError("invalid menu base revision")\n    if type(intent.expected_revision) is not int or intent.expected_revision < 0:
        raise ValueError("invalid expected revision")
    if head.state not in ("open", "tentative", "ambiguous"):
        raise ValueError("invalid head state")
    if ((head.state == "open" and
         (head.ingress_ref is not None or head.service_ref is not None)) or
        (head.state != "open" and
         (not _opaque(head.ingress_ref) or not _opaque(head.service_ref)))):
        raise ValueError("inconsistent head")


def review_service_selection(head: SelectionHead, intent: SelectionIntent):
    """Return (classification, immutable new head) for TEST POLICY ONLY.

    A first distinct message is merely TENTATIVE, never offer-ready. A second
    distinct message in the same menu epoch makes the request AMBIGUOUS, regardless
    of arrival order; another server-owned challenge and explicit confirmation
    are required. Replay is idempotent. Only a real transactional writer can
    maintain this state, after custody, ACL and revision checks.
    """
    _validate(head, intent)
    if intent.expected_revision != head.menu_base_revision:\n        raise ValueError("stale or future menu base revision")\n    if head.state == "open":\n        if head.revision != head.menu_base_revision:\n            raise ValueError("inconsistent open head revision")
        return ("tentative", replace(head, revision=head.revision + 1,
                                      state="tentative", ingress_ref=intent.ingress_ref,
                                      service_ref=intent.service_ref))
    if intent.ingress_ref == head.ingress_ref:
        if intent.service_ref != head.service_ref:
            raise ValueError("same ingress claims different service")
        return ("replay_no_permission", head)
    if head.state == "ambiguous":
        return ("needs_new_challenge", head)
    return ("ambiguous_no_offer", replace(head, state="ambiguous", revision=head.revision + 1))
