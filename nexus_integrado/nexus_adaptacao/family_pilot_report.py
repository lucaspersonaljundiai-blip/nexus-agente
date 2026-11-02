"""Operator-only factual results and technical report of fictional challenge.

No patient names/phones, free text complaints or clinical health data.
Facts come from the actual PostgreSQL tables. Missing external Meta delivery,
Render HTTP failures and network-latency instrumentation are explicitly
UNVERIFIED instead of being shown as success.
"""
from __future__ import annotations

from .family_pilot_window import bootstrap, phase, phase_reply

_ROLES = ("PAI","ESPOSA","MAE","IRMA","MEDICO")


def prepare_family_report(cur, clinic_id: str, *, episodes_enabled=False) -> dict:
    if not isinstance(clinic_id,str) or not clinic_id:
        raise ValueError("Missing tenant")
    if type(episodes_enabled) is not bool:
        raise ValueError('Explicit episode reporting mode required')
    bootstrap(cur)
    # Old report callers must fail closed after migration, even when there is
    # only one historical (already cancelled) row. Reading a catalogue does not
    # activate the feature or execute a migration.
    cur.execute("""SELECT EXISTS (SELECT 1 FROM pg_attribute
        WHERE attrelid=to_regclass('nexus_family_pilot_bookings')
          AND attname='episode_id' AND NOT attisdropped)""")
    migrated=cur.fetchone()
    if migrated not in ((True,), (False,)):
        raise ValueError('Report schema evidence unavailable')
    if migrated[0] is not episodes_enabled:
        raise ValueError('Explicit episode-aware report required for migrated schema')
    state=phase(cur, clinic_id)
    cur.execute("""SELECT role,consent_confirmed FROM nexus_family_pilot_contacts
        WHERE clinic_id=%s""",(clinic_id,))
    enrolled={r[0]:bool(r[1]) for r in cur.fetchall()}
    # These are ledger states, not release proofs or fresh availability.
    # Admission continues to require the occupancy/release authority.
    history=[]
    current={}
    if episodes_enabled:
        cur.execute("""SELECT f.role,f.slot_id,f.episode_id,j.booking_id,j.state,
            b.active,b.pending,b.revision,b.starts,b.ends
            FROM nexus_family_pilot_bookings f
            LEFT JOIN nexus_family_calendar_writes j ON j.clinic_id=f.clinic_id
                AND j.contact_digest=f.contact_digest AND j.slot_id=f.slot_id
                AND j.source_event_digest=f.confirmation_event_digest
            LEFT JOIN morpheus_changes_v1.bookings b ON b.clinic=j.clinic_id
                AND b.booking=j.booking_id
            WHERE f.clinic_id=%s ORDER BY f.created_at,f.episode_id""",(clinic_id,))
        seen=set()
        for role,slot,episode,booking,write_state,active,pending,revision,start,end in cur.fetchall():
            if episode in seen or role not in _ROLES[:4]:
                raise ValueError('Ambiguous episode report')
            seen.add(episode)
            proven=(write_state=='applied' and type(active) is bool and
                    type(revision) is int and revision in (0,1,2) and
                    start is not None and end is not None)
            status=('cancelled' if proven and not active and pending is None else
                    'change_pending' if proven and pending is not None else
                    'confirmed' if proven and active else 'unresolved')
            item=dict(role=role.lower(),episode_id=episode,booking_id=booking,
                original_slot=slot,status=status,revision=revision,
                starts_at_utc=start.isoformat() if start is not None else None,
                ends_at_utc=end.isoformat() if end is not None else None)
            history.append(item)
            if status=='confirmed':
                if role in current:raise ValueError('Multiple current episodes for participant')
                current[role]=item
        # The initial offered slot is not the destination after rescheduling.
        booked={role:item['original_slot'] if item['revision']==0 else None
                for role,item in current.items()}
    else:
        cur.execute("""SELECT role,slot_id FROM nexus_family_pilot_bookings
            WHERE clinic_id=%s""",(clinic_id,))
        records=cur.fetchall()
        booked={role:slot for role,slot in records}
        if len(booked)!=len(records):
            raise ValueError('Historical bookings require episode-aware report')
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
                    **({"current_episode":current.get(role)} if episodes_enabled else {}),
                }
                for role in _ROLES[:4]
            },
            "fictional_confirmed": len(booked),
            **({"episodes":history,"historical_episode_count":len(history),
                "cancelled_episode_count":sum(x['status']=='cancelled' for x in history),
                "unresolved_episode_count":sum(x['status'] in ('unresolved','change_pending') for x in history),
                "availability_verified_by_report":False} if episodes_enabled else {}),
            "unique_slots": (None if episodes_enabled else len(set(booked.values()))==len(booked)),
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
        " | total confirmado: "+str(appointments["fictional_confirmed"])+
        ((" | episodios historicos: "+str(appointments['historical_episode_count'])+
          " | cancelados: "+str(appointments['cancelled_episode_count'])+
          " | pendentes/incertos: "+str(appointments['unresolved_episode_count']))
         if 'historical_episode_count' in appointments else '')+"\n"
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


