"""Five-minute fictional booking window with PostgreSQL database clock.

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
    CONSTRAINT five_minutes_only CHECK (closes_at=opens_at + INTERVAL '5 minutes')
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
def configure(cur, clinic_id: str, *, starts_at: datetime) -> dict:
    """One test window per clinic: don't quietly re-open finished challenges.

    Must be called only after authenticating the designated owner command.
    Uses clock_timestamp for current DB time; no client clock trust.
    """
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
        (clinic_id,opens_at,closes_at)
        VALUES (%s,%s,%s)
        ON CONFLICT (clinic_id) DO NOTHING RETURNING opens_at,closes_at""",
        (clinic_id, starts_at, starts_at + timedelta(minutes=5)))
    row = cur.fetchone()
    if row is None:
        raise PermissionError("A scheduling window already exists")
    return {"configured": True, "opens_at_utc": row[0].isoformat(),
            "closes_at_utc": row[1].isoformat(),
            "duration_seconds": 300}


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
        return "DESAFIO ENCERRADO. Os cinco minutos terminaram; nenhuma nova reserva sera aceita."
    if which == "unscheduled":
        return "O operador ainda nao marcou o horario de abertura do desafio."
    if which == "open":
        return "AGENDA ABERTA por cinco minutos. Responda rapidamente."
    raise ValueError("Unknown booking window state")
