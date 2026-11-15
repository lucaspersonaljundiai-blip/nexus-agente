"""V6 standalone test admission: no inherited run authority or provider writes.

This module deliberately has no network or database side effects. The private
runtime must enforce this decision inside its own transaction before START.
"""
from dataclasses import dataclass
from datetime import datetime
from enum import Enum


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


def decide(g: V6Gate) -> Decision:
    if not isinstance(g, V6Gate):
        return Decision.DENY
    times = (g.now, g.opens_at, g.closes_at, g.authority_until)
    if any(not isinstance(t, datetime) or t.tzinfo is None or t.utcoffset() is None for t in times):
        return Decision.DENY
    if not (g.opens_at <= g.now < g.closes_at and g.now < g.authority_until):
        return Decision.DENY
    if not (g.run_id.startswith("nia-v6-") and g.calendar_id and
            g.db_namespace.startswith("nexus_v6_")):
        return Decision.DENY
    if not (g.relay_off_verified is True and g.leases_zero_verified is True
            and g.namespace_exclusive_verified is True):
        return Decision.DENY
    return Decision.ALLOW
