"""Operator-only factual results and technical report of fictional challenge.

No patient names/phones, free text complaints or clinical health data.
Facts come from the actual PostgreSQL tables. Missing external Meta delivery,
Render HTTP failures and network-latency instrumentation are explicitly
UNVERIFIED instead of being shown as success.
"""
from __future__ import annotations

from .family_pilot_window import bootstrap, phase, phase_reply

_ROLES = ("PAI","ESPOSA","MAE","IRMA","MEDICO")


def prepare_family_report(cur, clinic_id: str) -> dict:
    if not isinstance(clinic_id,str) or not clinic_id:
        raise ValueError("Missing tenant")
    bootstrap(cur)
    state=phase(cur, clinic_id)
    cur.execute("""SELECT role,consent_confirmed FROM nexus_family_pilot_contacts
        WHERE clinic_id=%s""",(clinic_id,))
    enrolled={r[0]:bool(r[1]) for r in cur.fetchall()}
    cur.execute("""SELECT role,slot_id FROM nexus_family_pilot_bookings
        WHERE clinic_id=%s""",(clinic_id,))
    booked={role:slot for role,slot in cur.fetchall()}
    cur.execute("""SELECT delivery_state,COUNT(*) FROM nexus_family_pilot_events
        WHERE clinic_id=%s GROUP BY delivery_state""",(clinic_id,))
    provider={state:int(count) for state,count in cur.fetchall()}
    cur.execute("""SELECT outcome,COUNT(*) FROM nexus_family_pilot_audit
        WHERE clinic_id=%s GROUP BY outcome""",(clinic_id,))
    outcomes={name:int(count) for name,count in cur.fetchall()}
    # Legacy counts remain separate from per-response correlated evidence.
    from .family_pilot_pg import _META_STATUS_SQL
    cur.execute(_META_STATUS_SQL)
    cur.execute("""SELECT provider_state,COUNT(*) FROM nexus_family_pilot_meta_statuses
        WHERE clinic_id=%s GROUP BY provider_state""",(clinic_id,))
    meta_receipts={state:int(count) for state,count in cur.fetchall()}
    from .family_pilot_receipts import install_schema
    install_schema(cur)
    cur.execute("""SELECT COUNT(DISTINCT r.event_digest),
        COUNT(DISTINCT CASE WHEN s.provider_state IN ('delivered','read')
                           THEN r.event_digest END),
        COUNT(DISTINCT CASE WHEN s.provider_state='failed' THEN r.event_digest END),
        COUNT(DISTINCT CASE WHEN s.provider_state IS NOT NULL THEN r.event_digest END)
        FROM nexus_family_reply_refs r LEFT JOIN nexus_family_reply_receipts s
          ON s.clinic_id=r.clinic_id AND s.provider_ref=r.provider_ref
        WHERE r.clinic_id=%s""", (clinic_id,))
    linked, delivered, failed, matched = (int(value) for value in cur.fetchone())
    cur.execute("""SELECT opens_at,closes_at FROM nexus_family_pilot_window
        WHERE clinic_id=%s""",(clinic_id,))
    row=cur.fetchone()
    return {
        "lab_only": True,
        "window": {
            "status": state,
            "opens_at_utc": row[0].isoformat() if row else None,
            "closes_at_utc": row[1].isoformat() if row else None,
            "duration_seconds": int((row[1]-row[0]).total_seconds()) if row else None,
        },
        "appointments": {
            "participants": {
                role.lower(): {
                    "enrolled": role in enrolled,
                    "consent": enrolled.get(role),
                    "booked_slot": booked.get(role),
                    "confirmed": role in booked,
                }
                for role in _ROLES[:4]
            },
            "fictional_confirmed": len(booked),
            "unique_slots": len(set(booked.values()))==len(booked),
            "missed_participants": [
                role.lower() for role in _ROLES[:4] if role not in booked
            ] if state=="closed" else None,
            "no_real_google_appointments": True,
        },
        "doctor": {
            "enrolled": "MEDICO" in enrolled,
            "consent": enrolled.get("MEDICO"),
            "read_only": True,
        },
        "technical": {
            "inbound_processed_events": sum(provider.values()),
            "outbound_meta_accepted": provider.get("accepted",0),
            "outbound_unknown": provider.get("unknown",0)+provider.get("attempted",0),
            "outbound_pending": provider.get("queued",0),
            "outbound_none": provider.get("none",0),
            "simultaneous_slot_conflicts": outcomes.get("slot_conflict",0),
            "before_open_rejections": outcomes.get("before_open",0),
            "after_close_rejections": outcomes.get("after_close",0),
            "event_outcomes": outcomes,
            "meta_status_events": {
                "sent": meta_receipts.get("sent",0),
                "delivered": meta_receipts.get("delivered",0),
                "read": meta_receipts.get("read",0),
                "failed": meta_receipts.get("failed",0),
            },
            "meta_statuses_correlated_with_outgoing_reply": matched > 0,
            "responses_with_provider_reference": linked,
            "responses_with_delivery_receipt": delivered,
            "responses_with_failure_receipt": failed,
            "device_delivery": "provider_receipts_correlated" if delivered else "not_verified_by_this_report",
            "render_http_error_counts": "not_instrumented_in_database",
            "response_latency_ms": "not_instrumented",
            "unexpected_internal_errors": "not_instrumented",
            "no_premature_success_claim": True,
        },
        "messages_sent_by_this_report": 0,
        "financial_cost_claim": "not_measured",
    }


def render_family_report(report: dict) -> str:
    window = report["window"]
    appointments=report["appointments"]
    technical=report["technical"]
    participants=appointments["participants"]
    roster="; ".join(
        name.upper()+": "+("CONFIRMADO" if state["confirmed"]
                          else "SEM RESERVA")
        for name,state in participants.items())
    return (
        "RELATORIO NEXUS - DESAFIO FICTICIO\n"
        "Janela: "+window["status"]+
        " | abertura UTC: "+str(window["opens_at_utc"])+
        " | encerramento UTC: "+str(window["closes_at_utc"])+"\n"
        "AGENDAMENTOS: "+roster+
        " | total confirmado: "+str(appointments["fictional_confirmed"])+"\n"
        "TECNICO: eventos registrados: "+str(technical["inbound_processed_events"])+
        " | Meta aceitou envios: "+str(technical["outbound_meta_accepted"])+
        " | envios incertos: "+str(technical["outbound_unknown"])+
        " | fila: "+str(technical["outbound_pending"])+
        " | retornos da Meta [enviado/entregue/lido/falhou]: "+
        "/".join(str(technical["meta_status_events"][k])
                 for k in ("sent","delivered","read","failed"))+
        " | respostas com recibo de entrega vinculado: "+str(technical["responses_with_delivery_receipt"])+
        " | conflitos de horario: "+str(technical["simultaneous_slot_conflicts"])+
        " | antes da abertura: "+str(technical["before_open_rejections"])+
        " | depois do encerramento: "+str(technical["after_close_rejections"])+"\n"
        "Recibos indicam entrega informada pela Meta. Sem medicao aqui: latencia, erros HTTP/Render e "
        "falhas internas que nao foram registradas no banco. "
        "Nenhum agendamento real realizado."
    )


