"""V6 independent TEST admission boundary.

Pure, fail-closed policy. Only a trusted private runtime can supply the
verified values; it MUST re-evaluate admission under database locks before
starting any work. This module never connects to a provider.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
import re


class Decision(str, Enum):
    ALLOW = "ALLOW"
    DENY = "DENY"


@dataclass(frozen=True)
class V6Gate:
    now: datetime
    opens_at: datetime
    closes_at: datetime
    authority_until: datetime
    run_id: str
    calendar_id: str
    db_namespace: str
    relay_off_verified: bool
    leases_zero_verified: bool
    namespace_exclusive_verified: bool


_RUN_ID = re.compile(r"nia-v6-[a-z0-9][a-z0-9-]{4,80}\Z")
_NAMESPACE = re.compile(r"nexus_v6_[a-z0-9][a-z0-9_]{2,63}\Z")
_CALENDAR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{2,250}\Z")


def decide(g: V6Gate) -> Decision:
    """An ALLOW is only a preflight result, not START or a WRITE grant."""
    if type(g) is not V6Gate:
        return Decision.DENY
    times = (g.now, g.opens_at, g.closes_at, g.authority_until)
    if any(type(t) is not datetime or t.tzinfo is None or t.utcoffset() is None
           for t in times):
        return Decision.DENY
    if not (g.opens_at < g.closes_at <= g.authority_until
            and g.opens_at <= g.now < g.closes_at
            and g.closes_at - g.opens_at <= timedelta(hours=1)
            and g.authority_until - g.closes_at <= timedelta(hours=2)):
        return Decision.DENY
    if (type(g.run_id) is not str or not _RUN_ID.fullmatch(g.run_id)
            or type(g.db_namespace) is not str
            or not _NAMESPACE.fullmatch(g.db_namespace)
            or type(g.calendar_id) is not str
            or not _CALENDAR.fullmatch(g.calendar_id)
            or g.calendar_id.strip().lower() in
                ("primary", "principal", "default", "personal")):
        return Decision.DENY
    if not (g.relay_off_verified is True
            and g.leases_zero_verified is True
            and g.namespace_exclusive_verified is True):
        return Decision.DENY
    return Decision.ALLOW


@dataclass(frozen=True)
class V6WriteGate:
    """Runtime evidence for an actual write, separate from START preflight.

    Private caller MUST refresh these facts transactionally and not trust
    caller-supplied booleans as an authorization source.
    """
    now: datetime
    opens_at: datetime
    closes_at: datetime
    authority_until: datetime
    run_id: str
    calendar_id: str
    db_namespace: str
    relay_on_verified: bool
    lease_valid_verified: bool
    namespace_exclusive_verified: bool
    consent_current_verified: bool


def decide_write(g: V6WriteGate) -> Decision:
    if type(g) is not V6WriteGate:
        return Decision.DENY
    times = (g.now, g.opens_at, g.closes_at, g.authority_until)
    if any(type(t) is not datetime or t.tzinfo is None or t.utcoffset() is None
           for t in times):
        return Decision.DENY
    if not (g.opens_at < g.closes_at <= g.authority_until
            and g.opens_at <= g.now < g.closes_at
            and g.closes_at - g.opens_at <= timedelta(hours=1)
            and g.authority_until - g.closes_at <= timedelta(hours=2)):
        return Decision.DENY
    if (type(g.run_id) is not str or not _RUN_ID.fullmatch(g.run_id)
            or type(g.db_namespace) is not str
            or not _NAMESPACE.fullmatch(g.db_namespace)
            or type(g.calendar_id) is not str or not _CALENDAR.fullmatch(g.calendar_id)
            or g.calendar_id.strip().lower() in
                ("primary", "principal", "default", "personal")):
        return Decision.DENY
    if not (g.relay_on_verified is True and g.lease_valid_verified is True
            and g.namespace_exclusive_verified is True
            and g.consent_current_verified is True):
        return Decision.DENY
    return Decision.ALLOW
