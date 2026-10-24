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
    # Additive ledger: preserve the original offer/day record and account for
    # an offer retried on a later *local* day. No migration of old rows.
    db.execute('''CREATE TABLE IF NOT EXISTS cascade_contact_retries_by_day (
        clinic_id TEXT NOT NULL, offer_id TEXT NOT NULL,
        patient_token TEXT NOT NULL, local_day TEXT NOT NULL,
        reserved_at TEXT NOT NULL,
        PRIMARY KEY(clinic_id,offer_id,local_day))''')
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
    offer uses its original reservation on the same local day. A retry after
    local midnight reserves one additional daily unit, without rewriting the
    original audit row; replays that day share the new reservation. Distinct
    offers consume distinct capacity. Never infer external delivery.
    """
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('Timezone-aware timestamp required')
    if any(not isinstance(x, str) or not x for x in (clinic_id, patient_token, offer_id)):
        raise ValueError('Clinic, patient and offer required')
    policy = db.execute('SELECT max_daily,timezone_name FROM cascade_contact_policy '
                        'WHERE clinic_id=?', (clinic_id,)).fetchone()
    if policy is None:
        return True  # backwards-compatible clinic with no local opt-in
    local_day = now.astimezone(ZoneInfo(policy[1])).date().isoformat()
    existing = db.execute('SELECT patient_token,local_day FROM cascade_contact_attempts '
                          'WHERE clinic_id=? AND offer_id=?',
                          (clinic_id, offer_id)).fetchone()
    if existing is not None:
        if existing[0] != patient_token:
            raise ValueError('Offer ID reused for another patient')
        if existing[1] == local_day:
            return True
        replay_today = db.execute('''SELECT 1 FROM cascade_contact_retries_by_day
            WHERE clinic_id=? AND offer_id=? AND local_day=?''',
            (clinic_id, offer_id, local_day)).fetchone()
        if replay_today is not None:
            return True
    count = db.execute('''SELECT
        (SELECT COUNT(*) FROM cascade_contact_attempts
         WHERE clinic_id=? AND patient_token=? AND local_day=?) +
        (SELECT COUNT(*) FROM cascade_contact_retries_by_day
         WHERE clinic_id=? AND patient_token=? AND local_day=?)''',
        (clinic_id, patient_token, local_day,
         clinic_id, patient_token, local_day)).fetchone()[0]
    if count >= policy[0]:
        return False
    if existing is not None:
        # This insert shares the caller's SQLite write transaction with the
        # lease; rollback or concurrent workers cannot consume capacity twice.
        db.execute('''INSERT INTO cascade_contact_retries_by_day
            (clinic_id,offer_id,patient_token,local_day,reserved_at)
            VALUES (?,?,?,?,?)''',
            (clinic_id, offer_id, patient_token, local_day,
             now.astimezone(timezone.utc).isoformat()))
        return True
    db.execute('''INSERT INTO cascade_contact_attempts
        (clinic_id,offer_id,patient_token,local_day,reserved_at)
        VALUES (?,?,?,?,?)''',
        (clinic_id, offer_id, patient_token, local_day,
         now.astimezone(timezone.utc).isoformat()))
    return True
