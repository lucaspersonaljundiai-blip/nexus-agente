"""Finite fictional booking window with PostgreSQL database clock.

The operator specifies start in Sao Paulo local time. Enrollment/consent
may happen beforehand. Patients cannot book or select before the start or
after the deadline. Confirmations are checked INSIDE the same transaction
that inserts the fictional booking. No scheduler, Meta send or actual booking.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .family_pilot_schema import schema_boundary

_WINDOW_DDL = """CREATE TABLE IF NOT EXISTS nexus_family_pilot_window (
    clinic_id TEXT PRIMARY KEY,
    opens_at TIMESTAMPTZ NOT NULL,
    closes_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
    duration_seconds INTEGER NOT NULL DEFAULT 300,
    active_run_id TEXT,
    CONSTRAINT finite_duration_only CHECK (duration_seconds IN (300,600,7200)
        AND closes_at=opens_at + duration_seconds * INTERVAL '1 second')
)"""
_AUDIT_DDL = """CREATE TABLE IF NOT EXISTS nexus_family_pilot_audit (
    clinic_id TEXT NOT NULL,
    event_digest TEXT NOT NULL,
    role TEXT NOT NULL,
    event_kind TEXT NOT NULL
      CHECK(event_kind IN ('patient','doctor','status')),
    outcome TEXT NOT NULL
      CHECK(outcome IN (
        'before_open','after_close','waiting_consent',
        'consented','opted_out','prompt','confirmed',
        'slot_conflict','doctor_view','delivery_status')),
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
    PRIMARY KEY(clinic_id,event_digest)
)"""


def bootstrap(cur) -> None:
    """Explicit migration primitive; never call from a request/phase check."""
    cur.execute(_WINDOW_DDL)
    cur.execute(_AUDIT_DDL)


def parse_local_start(day: str, clock: str) -> datetime:
    """Brazil local YYYY-MM-DD HH:MM converted to UTC with roundtrip check."""
    if (type(day) is not str or type(clock) is not str or
            len(day) != 10 or len(clock) != 5):
        raise ValueError("Data ou hora invalida")
    try:
        local = datetime.strptime(day + " " + clock, "%Y-%m-%d %H:%M")
    except ValueError:
        raise ValueError("Data ou hora invalida") from None
    tz = ZoneInfo("America/Sao_Paulo")
    aware = local.replace(tzinfo=tz)
    if aware.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None) != local:
        raise ValueError("Horario local inexistente")
    return aware.astimezone(timezone.utc)


@schema_boundary
def configure(cur, clinic_id: str, *, starts_at: datetime, duration_seconds: int = 300) -> dict:
    """One test window per clinic: don't quietly re-open finished challenges.

    Must be called only after authenticating the designated owner command.
    Uses clock_timestamp for current DB time; no client clock trust.
    """
    if type(duration_seconds) is not int or duration_seconds not in (300,600,7200):
        raise ValueError("Duration requires an explicitly approved finite profile")
    if not isinstance(clinic_id,str) or not clinic_id:
        raise ValueError("Invalid clinic")
    if (not isinstance(starts_at, datetime) or starts_at.tzinfo is None
            or starts_at.utcoffset() is None):
        raise ValueError("Timestamp must be timezone aware")
    cur.execute("""SELECT CLOCK_TIMESTAMP()""")
    now = cur.fetchone()[0]
    if starts_at <= now or starts_at > now + timedelta(days=30):
        raise ValueError("Start must be in the future, within 30 days")
    cur.execute("""INSERT INTO nexus_family_pilot_window
        (clinic_id,opens_at,closes_at,duration_seconds)
        VALUES (%s,%s,%s,%s)
        ON CONFLICT (clinic_id) DO NOTHING RETURNING opens_at,closes_at""",
        (clinic_id, starts_at, starts_at + timedelta(seconds=duration_seconds), duration_seconds))
    row = cur.fetchone()
    if row is None:
        raise PermissionError("A scheduling window already exists")
    return {"configured": True, "opens_at_utc": row[0].isoformat(),
            "closes_at_utc": row[1].isoformat(),
            "duration_seconds": duration_seconds}


@schema_boundary
def phase(cur, clinic_id: str, *, lock: bool = False) -> str:
    """A DB-clock verdict: unscheduled, waiting, open or closed.

    lock=True serializes confirmation with rescheduling/configuration.
    """
    cur.execute("""SELECT opens_at,closes_at FROM nexus_family_pilot_window
        WHERE clinic_id=%s""" + (" FOR SHARE" if lock else ""),
        (clinic_id,))
    row = cur.fetchone()
    if row is None:
        return "unscheduled"
    cur.execute("SELECT CLOCK_TIMESTAMP()")
    now = cur.fetchone()[0]
    if now < row[0]:
        return "waiting"
    return "open" if now < row[1] else "closed"


def phase_reply(which: str) -> str:
    if which == "waiting":
        return "O desafio ainda nao abriu. Aguarde o horario anunciado."
    if which == "closed":
        return "DESAFIO ENCERRADO. O prazo terminou; nenhuma nova reserva sera aceita."
    if which == "unscheduled":
        return "O operador ainda nao marcou o horario de abertura do desafio."
    if which == "open":
        return "AGENDA ABERTA ate o encerramento programado."
    raise ValueError("Unknown booking window state")



@schema_boundary
def locked_current_window(cur, clinic_id: str) -> dict:
    """Read active projection under SHARE lock, then fresh DB time; no mutation.

    Caller owns transaction. This is not authorization or permission provisioning.
    Requires explicitly reviewed two-hour schema; missing metadata fails closed.
    """
    cur.execute('SELECT opens_at,closes_at,duration_seconds,active_run_id '
                'FROM nexus_family_pilot_window WHERE clinic_id=%s FOR SHARE',
                (clinic_id,))
    row = cur.fetchone()
    if row is None:
        raise PermissionError('Scheduling window required')
    if row[3] is not None:
        cur.execute('SELECT opens_at,closes_at,duration_seconds FROM '
                    'nexus_family_pilot_window_history WHERE clinic_id=%s AND run_id=%s',
                    (clinic_id,row[3]))
        if cur.fetchone() != row[:3]:
            raise PermissionError('Immutable window evidence mismatch')
    cur.execute('SELECT CLOCK_TIMESTAMP()')
    now = cur.fetchone()[0]
    return dict(opens_at=row[0], closes_at=row[1], duration_seconds=row[2],
                run_id=row[3], database_now=now)


@schema_boundary
def replace_closed_window(cur, clinic_id: str, *, run_id: str,
        expected_opens_at: datetime, expected_closes_at: datetime,
        expected_run_id: str | None, starts_at: datetime,
        actor_id: str, approval_id: str, reason: str,
        approval_expires_at: datetime, duration_seconds: int = 7200) -> dict:
    """Explicit privileged administrative replacement, NEVER automatic START.

    Caller MUST independently authenticate actor and verify approval for exact
    clinic, previous revision, new run and start. Strings are audit references,
    not proof of approval. Caller MUST roll back entire transaction on failure;
    never retry uncertain commit. Locks serialize with booking SHARE locks.
    Existing sessions/bookings/events/consents are not erased or reenrolled.
    The old window is archived intact; the new run is distinct and immutable.
    """
    if type(duration_seconds) is not int or duration_seconds not in (300,600,7200):raise ValueError('Explicit finite duration required')
    from hashlib import sha256
    import re
    if (any(type(v) is not str or not 1 <= len(v) <= 256
            or any(ord(c) < 32 or ord(c) == 127 for c in v)
            for v in (clinic_id, actor_id, approval_id, reason))
            or type(run_id) is not str
            or not re.fullmatch(r'[A-Za-z0-9_-]{16,128}', run_id)
            or (expected_run_id is not None and type(expected_run_id) is not str)):
        raise ValueError('Explicit administrative revision references required')
    for value in (expected_opens_at, expected_closes_at, starts_at, approval_expires_at):
        if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('Aware revision timestamps required')
    cur.execute('SELECT opens_at,closes_at,duration_seconds,active_run_id,created_at '
                'FROM nexus_family_pilot_window WHERE clinic_id=%s FOR UPDATE', (clinic_id,))
    old = cur.fetchone()
    if (old is None or old[0] != expected_opens_at or old[1] != expected_closes_at
            or old[3] != expected_run_id or old[2] not in (300,600,7200)
            or old[1] != old[0]+timedelta(seconds=old[2])):
        raise PermissionError('Scheduling revision changed; review again')
    cur.execute('SELECT CLOCK_TIMESTAMP()')
    now = cur.fetchone()[0]
    if (now < old[1] or not now < starts_at <= now+timedelta(days=30)
            or not now < approval_expires_at <= now+timedelta(days=1)):
        raise PermissionError('Closed prior window and current approval required')
    previous = old[3]
    if previous is None:
        previous = 'legacy_' + sha256((clinic_id+'\0'+old[0].isoformat()+'\0'+old[1].isoformat()).encode()).hexdigest()
        cur.execute('INSERT INTO nexus_family_pilot_window_history '
            '(run_id,clinic_id,opens_at,closes_at,duration_seconds,source_created_at,'
            'previous_run_id,actor_id,approval_id,reason,recorded_at) '
            'VALUES (%s,%s,%s,%s,%s,%s,NULL,%s,%s,%s,%s)',
            (previous,clinic_id,old[0],old[1],old[2],old[4],actor_id,approval_id,reason,now))
    else:
        cur.execute('SELECT opens_at,closes_at,duration_seconds FROM '
            'nexus_family_pilot_window_history WHERE clinic_id=%s AND run_id=%s',
            (clinic_id,previous))
        if cur.fetchone() != old[:3]:
            raise PermissionError('Immutable window evidence mismatch')
    closes_at = starts_at+timedelta(seconds=duration_seconds)
    cur.execute('INSERT INTO nexus_family_pilot_window_history '
        '(run_id,clinic_id,opens_at,closes_at,duration_seconds,source_created_at,'
        'previous_run_id,actor_id,approval_id,reason,recorded_at) '
        'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
        (run_id,clinic_id,starts_at,closes_at,duration_seconds,now,previous,actor_id,approval_id,reason,now))
    # Clock barrier after all potentially blocking history INSERTs.
    cur.execute('SELECT CLOCK_TIMESTAMP()')
    fresh = cur.fetchone()[0]
    if not now <= fresh < min(starts_at,approval_expires_at):
        raise PermissionError('Revision deadline passed; roll back')
    cur.execute('UPDATE nexus_family_pilot_window SET opens_at=%s,closes_at=%s,'
        'duration_seconds=%s,active_run_id=%s WHERE clinic_id=%s '
        'AND opens_at=%s AND closes_at=%s AND active_run_id IS NOT DISTINCT FROM %s',
        (starts_at,closes_at,duration_seconds,run_id,clinic_id,expected_opens_at,expected_closes_at,expected_run_id))
    if cur.rowcount != 1:
        raise PermissionError('Scheduling revision changed; roll back')
    cur.execute('SELECT CLOCK_TIMESTAMP()')
    if not fresh <= cur.fetchone()[0] < min(starts_at,approval_expires_at):
        raise PermissionError('Revision deadline passed; roll back')
    return dict(configured=True, run_id=run_id, previous_run_id=previous,
                opens_at=starts_at, closes_at=closes_at, duration_seconds=duration_seconds)
