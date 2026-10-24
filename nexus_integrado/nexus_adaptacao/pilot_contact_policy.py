"""Opt-in SQLite budget for LOCAL automatic invitation attempts.

A reservation means a local outbox worker was *allowed to try* a handoff;
this ledger is not proof that WhatsApp was sent, delivered, or read. The
caller must own the DurableAgenda write transaction. No implicit commits.
"""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def bootstrap_contact_budget(db, clinic_id: str, *, max_daily: int | None = None,
                             timezone_name: str = 'America/Sao_Paulo') -> None:
    """Persist a per-clinic ceiling; omitting it inherits existing policy.

    An explicit lower ceiling is permitted, but raising an existing ceiling
    or changing its timezone requires a separately reviewed migration.
    """
    if not isinstance(clinic_id, str) or not clinic_id:
        raise ValueError('Clinic ID required')
    if max_daily is not None and (type(max_daily) is not int or not 1 <= max_daily <= 20):
        raise ValueError('Daily contact ceiling must be between 1 and 20')
    if not isinstance(timezone_name, str) or not timezone_name:
        raise ValueError('Clinic timezone required')
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ValueError('Unknown clinic timezone') from exc
    db.execute('''CREATE TABLE IF NOT EXISTS cascade_contact_policy (
        clinic_id TEXT PRIMARY KEY, max_daily INTEGER NOT NULL
        CHECK(max_daily BETWEEN 1 AND 20), timezone_name TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS cascade_contact_attempts (
        clinic_id TEXT NOT NULL, offer_id TEXT NOT NULL,
        patient_token TEXT NOT NULL, local_day TEXT NOT NULL,
        reserved_at TEXT NOT NULL, PRIMARY KEY(clinic_id,offer_id))''')
    row = db.execute('SELECT max_daily,timezone_name FROM cascade_contact_policy '
                     'WHERE clinic_id=?', (clinic_id,)).fetchone()
    if row is not None and max_daily is not None:
        if row[1] != timezone_name or max_daily > row[0]:
            raise ValueError('Persisted contact ceiling cannot be relaxed or timezone changed')
        if max_daily < row[0]:
            db.execute('UPDATE cascade_contact_policy SET max_daily=? '
                       'WHERE clinic_id=?', (max_daily, clinic_id))
    elif row is None and max_daily is not None:
        db.execute('INSERT INTO cascade_contact_policy VALUES (?,?,?)',
                   (clinic_id, max_daily, timezone_name))


def reserve_contact(db, clinic_id: str, patient_token: str, offer_id: str,
                    *, now: datetime) -> bool:
    """Atomically reserve one local invitation, or return False at the ceiling.

    Called within the existing SQLite writer transaction. Retrying the same
    offer uses its original reservation, even after restart or policy reduction.
    Distinct offers consume distinct capacity. Never infer external delivery.
    """
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('Timezone-aware timestamp required')
    if any(not isinstance(x, str) or not x for x in (clinic_id, patient_token, offer_id)):
        raise ValueError('Clinic, patient and offer required')
    policy = db.execute('SELECT max_daily,timezone_name FROM cascade_contact_policy '
                        'WHERE clinic_id=?', (clinic_id,)).fetchone()
    if policy is None:
        return True  # backwards-compatible clinic with no local opt-in
    existing = db.execute('SELECT patient_token FROM cascade_contact_attempts '
                          'WHERE clinic_id=? AND offer_id=?',
                          (clinic_id, offer_id)).fetchone()
    if existing is not None:
        if existing[0] != patient_token:
            raise ValueError('Offer ID reused for another patient')
        return True
    local_day = now.astimezone(ZoneInfo(policy[1])).date().isoformat()
    count = db.execute('''SELECT COUNT(*) FROM cascade_contact_attempts
        WHERE clinic_id=? AND patient_token=? AND local_day=?''',
        (clinic_id, patient_token, local_day)).fetchone()[0]
    if count >= policy[0]:
        return False
    db.execute('''INSERT INTO cascade_contact_attempts
        (clinic_id,offer_id,patient_token,local_day,reserved_at)
        VALUES (?,?,?,?,?)''',
        (clinic_id, offer_id, patient_token, local_day,
         now.astimezone(timezone.utc).isoformat()))
    return True
