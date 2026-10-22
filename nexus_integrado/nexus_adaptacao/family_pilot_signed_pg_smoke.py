"""Signed Meta -> durable PostgreSQL pilot rehearsal using FICTIONAL contacts.

This synthetic integration test exercises the provider envelope, WhatsApp
message extraction, role matching, opt-in, three-field briefing, booking,
event replay, doctor view, five-minute closing and technical report.
No Meta network requests, no real phone numbers, no Google Calendar, no AI.
Synthetic PostgreSQL rows are removed even if an assertion fails.
"""
from __future__ import annotations

from datetime import timedelta
import hashlib
import hmac
import json

from .family_contacts_pg import _SCHEMA as CONTACT_DDL
from .family_pilot_window import bootstrap
from .family_pilot_pg import (
    _SESSION_SQL, _BOOKING_SQL, _EVENTS_SQL, _META_STATUS_SQL, SLOTS,
    _digest, ingest_pilot_message,
)
from .integration_envelope import inspect_signed_webhook
from .family_pilot_report import prepare_family_report

_CLINIC = "nexus-fake-meta-integration-smoke-20261022"
_PHONE = "1368227223044885"
_KEY = b"entirely-fictional-signed-family-lab-hmac-key-1234567"
_SECRET = b"entirely-fictional-meta-app-secret-12345678901"
# Intentionally NOT routable WhatsApp recipients; never call the Meta API.
_FAKE = (
    ("PAI", "5511000000001"),
    ("ESPOSA", "5511000000002"),
    ("MAE", "5511000000003"),
    ("IRMA", "5511000000004"),
    ("MEDICO", "5511000000005"),
)


def _synthetic_event(sender: str, content: str, message_id: str,
                     *, button: bool = False) -> bytes:
    return json.dumps({
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{
            "field": "messages",
            "value": {
                "messaging_product": "whatsapp",
                "metadata": {"phone_number_id": _PHONE},
                "messages": [{
                    "id": "wamid.fake." + message_id,
                    "from": sender,
                    "type": "button" if button else "text",
                    **({"button":{"payload":content,"text":"Sim, participo"}}
                       if button else {"text":{"body":content}}),
                }],
            },
        }]}],
    }, separators=(",", ":")).encode("utf-8")


def _wipe(cur):
    for table in (
        "nexus_family_pilot_meta_statuses",
        "nexus_family_pilot_events", "nexus_family_pilot_audit",
        "nexus_family_pilot_bookings", "nexus_family_pilot_sessions",
        "nexus_family_pilot_window", "nexus_family_pilot_contacts",
    ):
        cur.execute("DELETE FROM " + table + " WHERE clinic_id=%s",(_CLINIC,))


def run_signed_family_pilot_smoke(dsn: str) -> dict:
    if not isinstance(dsn,str) or not dsn.startswith(("postgresql://","postgres://")):
        raise ValueError("Missing internal PostgreSQL")
    import psycopg

    # DDL is benign and shared with the real trial, as in other smoke runs.
    with psycopg.connect(dsn,connect_timeout=5) as conn:
        with conn.cursor() as cur:
            for stmt in (CONTACT_DDL,_SESSION_SQL,_BOOKING_SQL,_EVENTS_SQL,_META_STATUS_SQL):
                cur.execute(stmt)
            bootstrap(cur)
            _wipe(cur)
            for role, fake in _FAKE:
                cur.execute("""INSERT INTO nexus_family_pilot_contacts
                    (clinic_id,role,contact_digest,consent_confirmed)
                    VALUES (%s,%s,%s,FALSE)""",
                    (_CLINIC, role,
                     _digest(_KEY,"family_contact",_CLINIC,fake)))
            cur.execute("SELECT clock_timestamp()")
            now=cur.fetchone()[0]
            cur.execute("""INSERT INTO nexus_family_pilot_window
                (clinic_id,opens_at,closes_at) VALUES(%s,%s,%s)""",
                (_CLINIC,now-timedelta(minutes=1),now+timedelta(minutes=4)))

    seq=0
    def send(role: str, command: str, *, replay: bytes | None = None,
             button: bool = False):
        nonlocal seq
        number=dict(_FAKE)[role]
        if replay is None:
            seq+=1
            raw=_synthetic_event(number,command,f"inbound-{seq:04d}",button=button)
        else:
            raw=replay
        signature="sha256="+hmac.new(_SECRET,raw,hashlib.sha256).hexdigest()
        envelope=inspect_signed_webhook(raw,signature,app_secret=_SECRET,
                                        clinic_phone_ids={_CLINIC:_PHONE})
        if not envelope["signature_verified"] or envelope["item_count"]!=1:
            raise AssertionError("Provider signature was not accepted")
        result=ingest_pilot_message(
            raw,clinic_id=_CLINIC,digest_key=_KEY,
            test_phone_number_id=_PHONE,dsn=dsn)
        return result,raw

    try:
        # A not-yet-consenting test participant never triggers an outbound
        # WhatsApp message or a queued delivery job.
        waiting,_=send("PAI","NEXUS PILOTO")
        if waiting["reply"] is not None or not waiting["new"]:
            raise AssertionError("Unconsented user generated an outbound reply")

        # Simulates pressing an approved quick-reply button, not typing.
        start,_=send("PAI","NEXUS_CONVITE_SIM",button=True)
        if not start["reply"] or "CLINICA FICTICIA" not in start["reply"]:
            raise AssertionError("Opt-in did not begin patient briefing")
        for word in ("1","1","2","1"):
            turn,_=send("PAI",word)
        if "CONFIRMAR" not in turn["reply"]:
            raise AssertionError("Booking selection not proposed")
        confirmed,raw=send("PAI","CONFIRMAR")
        if not confirmed["reply"] or "SIMULACAO CONFIRMADA" not in confirmed["reply"]:
            raise AssertionError("Fictitious confirmation was not recorded")
        duplicate,_=send("PAI","CONFIRMAR",replay=raw)
        if duplicate["new"] or duplicate["reply"]:
            raise AssertionError("Provider redelivery was not idempotent")

        medical,_=send("MEDICO","ACEITO")
        if not medical["reply"] or "PAI" not in medical["reply"]:
            raise AssertionError("Doctor role cannot see fictitious schedule")
        overview,_=send("MEDICO","AGENDA")
        if not overview["reply"] or "PAI" not in overview["reply"]:
            raise AssertionError("Doctor follow-up cannot read booked patient")

        # Simulate one SIGNED delivery-status webhook (no outbound call).
        seq+=1
        signed_status=json.dumps({
            "object":"whatsapp_business_account",
            "entry":[{"changes":[{"field":"messages","value":{
                "messaging_product":"whatsapp",
                "metadata":{"phone_number_id":_PHONE},
                "statuses":[{"id":"wamid.fake.provider-0001",
                    "recipient_id":dict(_FAKE)["PAI"],
                    "status":"delivered"}],
            }}]}],
        },separators=(",",":")).encode("utf-8")
        status_sig="sha256="+hmac.new(_SECRET,signed_status,hashlib.sha256).hexdigest()
        inspect_signed_webhook(signed_status,status_sig,app_secret=_SECRET,
                               clinic_phone_ids={_CLINIC:_PHONE})
        confirmed_status=ingest_pilot_message(
            signed_status,clinic_id=_CLINIC,digest_key=_KEY,
            test_phone_number_id=_PHONE,dsn=dsn)
        if not confirmed_status["new"] or confirmed_status["kind"]!="status":
            raise AssertionError("Signed provider status not recorded")

        # Reconfigure ONLY this throwaway clinic to a closed fixture,
        # representing the DB clock reaching the five-minute deadline.
        with psycopg.connect(dsn,connect_timeout=5) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT clock_timestamp()")
                now=cur.fetchone()[0]
                cur.execute("""UPDATE nexus_family_pilot_window
                    SET opens_at=%s,closes_at=%s WHERE clinic_id=%s""",
                    (now-timedelta(minutes=6),now-timedelta(minutes=1),_CLINIC))

        # Participation is allowed before/after the challenge. Only
        # appointment creation is time-bound. An invitation isn't a booking.
        accepted_late,_=send("ESPOSA","NEXUS_CONVITE_SIM",button=True)
        if ("Obrigado por aceitar" not in (accepted_late["reply"] or "") or
                "SIMULACAO CONFIRMADA" in (accepted_late["reply"] or "")):
            raise AssertionError("Late invitation consent was not deferred")
        late,_=send("ESPOSA","NEXUS PILOTO")
        if not late["reply"] or "DESAFIO ENCERRADO" not in late["reply"]:
            raise AssertionError("Late family member was allowed to book")
        denied,_=send("MAE","NEXUS_CONVITE_NAO",button=True)
        if denied["reply"] is not None:
            raise AssertionError("Refusing invite generated an outgoing reply")
        with psycopg.connect(dsn,connect_timeout=5) as conn:
            with conn.cursor() as cur:
                report=prepare_family_report(cur,_CLINIC)
                cur.execute("""SELECT COUNT(*) FROM nexus_family_pilot_bookings
                    WHERE clinic_id=%s""",(_CLINIC,))
                num=cur.fetchone()[0]
                if (num!=1 or report["window"]["status"]!="closed" or
                        report["appointments"]["fictional_confirmed"]!=1 or
                        report["technical"]["after_close_rejections"]<0 or
                        report["technical"]["device_delivery"]!="not_verified_by_this_report" or
                        report["technical"]["meta_status_events"]["delivered"]!=1 or
                        report["technical"]["meta_statuses_correlated_with_outgoing_reply"] is not False):
                    raise AssertionError("Technical report did not match provider events")
        return {
            "passed":True,
            "signed_whatsapp_envelopes":seq,
            "one_patient_booking":True,
            "doctor_overview":True,
            "unconsented_reply_suppressed":True,
            "invite_quick_replies_respected":True,
            "refusal_no_outbound":True,
            "provider_event_deduplication":True,
            "after_close_blocked":True,
            "report_accurate":True,
            "signed_status_ledger":True,
            "meta_api_calls":0,
            "real_appointment_writes":0,
        }
    finally:
        # Never leave a synthetic identity, conversation or appointment row.
        with psycopg.connect(dsn,connect_timeout=5) as conn:
            with conn.cursor() as cur:
                _wipe(cur)
