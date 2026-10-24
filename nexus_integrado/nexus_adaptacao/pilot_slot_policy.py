"""Durable opt-in for one-vacancy menus in the fictitious SQLite pilot.

The stored flag is deliberately monotonic: the local pilot has no operation
that relaxes a clinic already configured to invite one patient for one slot.
This does not fence Google/Meta or establish an authenticated channel.
"""
from __future__ import annotations


def bootstrap_single_slot(db, clinic_id: str, *, enforce: bool = False) -> None:
    """Create the per-clinic policy and optionally enable its strict mode.

    Must run inside the agenda's existing SQLite transaction. No implicit
    commit: rolling back the enclosing operation also rolls back enablement.
    """
    if type(enforce) is not bool:
        raise TypeError('Single-slot policy requires a boolean opt-in')
    db.execute('''CREATE TABLE IF NOT EXISTS cascade_slot_policy (
        clinic_id TEXT PRIMARY KEY,
        single_slot INTEGER NOT NULL CHECK(single_slot=1))''')
    if enforce:
        db.execute('''INSERT OR IGNORE INTO cascade_slot_policy
            (clinic_id,single_slot) VALUES (?,1)''', (clinic_id,))


def single_slot_required(db, clinic_id: str) -> bool:
    """Read the *current* persisted policy within the caller's transaction.

    Callers combine this with their preexisting in-memory single_slot flag.
    Reading at dispatch/reconciliation means older workers observe opt-in too.
    """
    return db.execute('''SELECT 1 FROM cascade_slot_policy
        WHERE clinic_id=? AND single_slot=1''', (clinic_id,)).fetchone() is not None


def automatic_menu_allowed(db, clinic_id: str, *, initiator: str,
                           option_ids: tuple[str, ...]) -> bool:
    """Guard old automatic menus at *every* acceptance/bridge boundary.

    Patient-initiated changes use separately authenticated application intent;
    this local predicate grants no identity or authorization by itself.
    """
    return (initiator != 'nexus' or not single_slot_required(db, clinic_id) or
            len(option_ids) == 1)
