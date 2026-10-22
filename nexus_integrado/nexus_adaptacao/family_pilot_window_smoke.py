"""Postgres verification of precise five-minute challenge and factual reports.

The only persistent change is creation of schema if not present. All
synthetic state is rolled back. No real WhatsApp sends or clinic records.
"""
from __future__ import annotations
from datetime import timedelta

from .family_pilot_window import bootstrap, phase
from .family_pilot_pg import (
    _SESSION_SQL,_BOOKING_SQL,_EVENTS_SQL,_patient_turn,
)
from .family_contacts_pg import _SCHEMA as _CONTACTS_SQL
from .family_pilot_report import prepare_family_report

_CLINIC="nexus-window-smoke-fictional-only"
_DIGEST="c"*64


def run_window_smoke(dsn:str)->dict:
    if not isinstance(dsn,str) or not dsn.startswith(("postgresql://","postgres://")):
        raise ValueError("Missing postgres")
    import psycopg
    with psycopg.connect(dsn,connect_timeout=5) as conn:
        with conn.cursor() as cur:
            for ddl in (_CONTACTS_SQL,_SESSION_SQL,_BOOKING_SQL,_EVENTS_SQL):
                cur.execute(ddl)
            bootstrap(cur)

    conn=psycopg.connect(dsn,connect_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT clock_timestamp()")
            now=cur.fetchone()[0]
            cur.execute("""INSERT INTO nexus_family_pilot_window
                (clinic_id,opens_at,closes_at) VALUES (%s,%s,%s)""",
                (_CLINIC,now+timedelta(minutes=2),
                 now+timedelta(minutes=7)))
            if phase(cur,_CLINIC)!="waiting":
                raise AssertionError("Window opened early")
            if not _patient_turn(cur,_CLINIC,_DIGEST,"NEXUS PILOTO",
                                 enforce_window=True).startswith(
                                     "O desafio ainda nao abriu"):
                raise AssertionError("Pre-start booking was accepted")
            cur.execute("""UPDATE nexus_family_pilot_window
                SET opens_at=%s,closes_at=%s WHERE clinic_id=%s""",
                (now-timedelta(minutes=1),now+timedelta(minutes=4),_CLINIC))
            if phase(cur,_CLINIC)!="open":
                raise AssertionError("Window not open in interval")
            cur.execute("""INSERT INTO nexus_family_pilot_contacts
                (clinic_id,role,contact_digest,consent_confirmed)
                VALUES (%s,'PAI',%s,TRUE)""",(_CLINIC,_DIGEST))
            for text in ("NEXUS PILOTO","1","1","2","1"):
                response=_patient_turn(cur,_CLINIC,_DIGEST,text,
                                       enforce_window=True)
            if "CONFIRMAR" not in response:
                raise AssertionError("Cannot select during open period")
            cur.execute("""UPDATE nexus_family_pilot_window
                SET opens_at=%s,closes_at=%s WHERE clinic_id=%s""",
                (now-timedelta(minutes=6),now-timedelta(minutes=1),_CLINIC))
            if phase(cur,_CLINIC)!="closed":
                raise AssertionError("Window failed to close")
            rejection=_patient_turn(cur,_CLINIC,_DIGEST,"CONFIRMAR",
                                     enforce_window=True)
            if not rejection.startswith("DESAFIO ENCERRADO"):
                raise AssertionError("Late confirmation was accepted")
            cur.execute("""SELECT count(*) FROM nexus_family_pilot_bookings
                WHERE clinic_id=%s""",(_CLINIC,))
            if cur.fetchone()[0]!=0:
                raise AssertionError("Late booking created")
            report=prepare_family_report(cur,_CLINIC)
            if (report["window"]["status"]!="closed" or
                    report["appointments"]["fictional_confirmed"]!=0 or
                    report["technical"]["device_delivery"]!="not_verified_by_this_report"):
                raise AssertionError("Untrue technical report")
        conn.rollback()
    finally:
        conn.rollback()
        conn.close()
    return {
        "passed":True,"window_seconds":300,
        "before_open_rejected":True,"on_time_selection_accepted":True,
        "late_confirmation_rejected":True,
        "technical_report_truthfulness":True,
        "synthetic_rows_retained":0,
        "outbound_messages":0,
    }
