"""Database-backed fictional clinic smoke test, zero WhatsApp sends.

Bootstraps the real PostgreSQL *schema* needed by the family pilot, then
exercises four wholly synthetic participants and one doctor's read-only
timetable inside a transaction that is ALWAYS rolled back.

No phone numbers, patient records or external API calls are used.
"""
from __future__ import annotations

from hashlib import sha256

from .family_contacts_pg import _SCHEMA as _CONTACTS_SQL
from .family_contacts_pg import _RECEIPTS as _ADMIN_EVENTS_SQL
from .family_pilot_pg import (
    _SESSION_SQL, _BOOKING_SQL, _EVENTS_SQL,
    _patient_turn, _doctor_view, SLOTS,
)

_SYNTHETIC_CLINIC = "nexus-internal-family-pg-smoke"
_ROLES = ("PAI", "ESPOSA", "MAE", "IRMA")
_SMOKE_TABLES = (
    "nexus_family_pilot_contacts", "nexus_family_pilot_admin_events",
    "nexus_family_pilot_sessions", "nexus_family_pilot_bookings",
    "nexus_family_pilot_events",
)


def _synthetic_row_counts(dsn: str) -> dict[str, int]:
    """Observe committed rows in a fresh read-only transaction, without cleanup."""
    import psycopg
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            counts = {}
            for table in _SMOKE_TABLES:
                # Table identifiers are constants; the clinic is always a parameter.
                cur.execute("SELECT COUNT(*) FROM " + table + " WHERE clinic_id=%s",
                            (_SYNTHETIC_CLINIC,))
                row = cur.fetchone()
                if row is None or type(row[0]) is not int or row[0] < 0:
                    raise RuntimeError("Synthetic row verification unavailable")
                counts[table] = row[0]
    return counts


def run_postgres_family_smoke(dsn: str) -> dict:
    if (not isinstance(dsn, str)
            or not dsn.startswith(("postgresql://", "postgres://"))):
        raise ValueError("PostgreSQL configuration required")
    import psycopg

    # Permanent DDL only: the tables have no synthetic data after the smoke.
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        with conn.cursor() as cur:
            for ddl in (
                    _CONTACTS_SQL, _ADMIN_EVENTS_SQL, _SESSION_SQL,
                    _BOOKING_SQL, _EVENTS_SQL):
                cur.execute(ddl)

    # Do not overwrite or remove pre-existing fixture rows to manufacture a pass.
    if any(_synthetic_row_counts(dsn).values()):
        raise RuntimeError("Synthetic smoke namespace is not empty")

    conn = psycopg.connect(dsn, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            digests = [
                sha256(("nexus-synthetic-role-" + role).encode("ascii")).hexdigest()
                for role in _ROLES
            ]
            for role, digest in zip(_ROLES, digests):
                cur.execute("""INSERT INTO nexus_family_pilot_contacts
                    (clinic_id,role,contact_digest,consent_confirmed)
                    VALUES (%s,%s,%s,TRUE)
                    ON CONFLICT (clinic_id,role) DO UPDATE
                    SET contact_digest=EXCLUDED.contact_digest,
                        consent_confirmed=TRUE""",
                    (_SYNTHETIC_CLINIC,role,digest))
                for word in ("NEXUS PILOTO", "1", "1", "2"):
                    response = _patient_turn(cur, _SYNTHETIC_CLINIC, digest, word)
                    if not response:
                        raise AssertionError("A patient prompt was empty")
            # Intentionally reproduce a race: both choose the same slot.
            for digest in digests[:2]:
                text = _patient_turn(cur, _SYNTHETIC_CLINIC, digest, "1")
                if "CONFIRMAR" not in text:
                    raise AssertionError("Separate confirmation absent")
            first = _patient_turn(cur, _SYNTHETIC_CLINIC,digests[0],"CONFIRMAR")
            second = _patient_turn(cur, _SYNTHETIC_CLINIC,digests[1],"CONFIRMAR")
            if "SIMULACAO CONFIRMADA" not in first:
                raise AssertionError("First test booking failed")
            if "Outro participante" not in second:
                raise AssertionError("Slot conflict not detected")
            for digest in digests[1:]:
                select = _patient_turn(cur, _SYNTHETIC_CLINIC,digest,"1")
                if "CONFIRMAR" not in select:
                    raise AssertionError("No free fictional slots")
                confirmed = _patient_turn(cur,_SYNTHETIC_CLINIC,digest,"CONFIRMAR")
                if "SIMULACAO CONFIRMADA" not in confirmed:
                    raise AssertionError("Fictional booking failed")
            cur.execute("""SELECT slot_id,role FROM nexus_family_pilot_bookings
                WHERE clinic_id=%s""", (_SYNTHETIC_CLINIC,))
            bookings = cur.fetchall()
            if (len(bookings) != 4 or len({r[0] for r in bookings}) != 4
                    or len({r[1] for r in bookings}) != 4):
                raise AssertionError("Double-booking or missing family role")
            report = _doctor_view(cur,_SYNTHETIC_CLINIC)
            if (not all(role in report for role in _ROLES)
                    or report.count(": LIVRE") != len(SLOTS) - 4):
                raise AssertionError("Fictional doctor's view is inconsistent")
        # Absolutely no synthetic patient rows survive.
        conn.rollback()
    finally:
        try:
            conn.rollback()
        finally:
            conn.close()
    # A successful rollback call alone is not an independent cleanup observation.
    remaining = _synthetic_row_counts(dsn)
    if any(remaining.values()):
        raise RuntimeError("Synthetic smoke cleanup not verified")
    return {
        "ok": True,
        "tested_on": "postgresql_transaction_rolled_back",
        "fictional_patients": 4,
        "doctor_view_checked": True,
        "simultaneous_slot_conflict_rejected": True,
        "durable_synthetic_bookings": remaining["nexus_family_pilot_bookings"],
        "durable_synthetic_rows": sum(remaining.values()),
        "cleanup_verified": True,
        "real_whatsapp_messages_sent": 0,
        "real_appointments_changed": 0,
    }
