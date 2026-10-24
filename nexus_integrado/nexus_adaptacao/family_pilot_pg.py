"""PostgreSQL-backed fictional WhatsApp family booking pilot (NO TRANSPORT).

Four enrolled family testers share one transactional, fictional timetable.
A separately enrolled doctor can query a read-only summary. Registration is
through family_contacts_pg, including one-way HMAC contact digests. This
module accepts ONLY signed Meta events already validated by the WSGI layer;
it never transmits anything or changes Google Calendar, medical records,
billing, or real appointments.

Questionnaire replies use fixed numeric choices; slot replies use offer-bound
codes. Arbitrary clinical narratives are neither recorded nor forwarded. Every WhatsApp event is deduplicated
before returning HTTP acknowledgment. Roles require individual opt-in.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, timedelta, timezone

from .integration_envelope import _reject_duplicate_json_fields

TEST_NUMBER = "1368227223044885"
SLOTS = (
    ("SEG09", "Segunda, 09h - fictício"),
    ("SEG10", "Segunda, 10h - fictício"),
    ("TER09", "Terça, 09h - fictício"),
    ("TER10", "Terça, 10h - fictício"),
    ("QUA14", "Quarta, 14h - fictício"),
)
MOTIVE = {"1": "avaliacao_ficticia", "2": "limpeza_ficticia",
          "3": "revisao_ficticia"}
VISIT = {"1": "primeira_consulta", "2": "retorno"}
EXAMS = {"1": "sim", "2": "nao", "3": "nao_sei"}
EXAM_KIND = {"1": "radiografia_ficticia", "2": "tomografia_ficticia",
             "3": "outro_exame_ficticio"}
MESSAGE_ID = re.compile(r"[A-Za-z0-9._:+/=-]{5,240}\Z")
PHONE = re.compile(r"[0-9]{10,15}\Z")
_STAGES = frozenset(("idle", "motive", "visit", "exams", "exam_kind",
                     "slots", "confirm", "booked", "stopped"))
_SESSION_SQL = """CREATE TABLE IF NOT EXISTS nexus_family_pilot_sessions (
  clinic_id TEXT NOT NULL, contact_digest TEXT NOT NULL,
  stage TEXT NOT NULL, motive TEXT, visit_kind TEXT, exams TEXT,
  exam_kind TEXT, selected_slot TEXT, offer_snapshot TEXT,
  PRIMARY KEY(clinic_id, contact_digest)
)"""
# Specification only: existing installations require separately authorized review
# and migration. CREATE IF NOT EXISTS above does NOT migrate existing tables.
# Never run DDL from a patient turn. Missing column fails closed on SELECT.
_OFFER_SCHEMA_UPGRADE_SQL = """ALTER TABLE nexus_family_pilot_sessions
    ADD COLUMN IF NOT EXISTS offer_snapshot TEXT"""
# Proposed pilot UX/TTL, not approved business policy; review before activation.
_OFFER_TTL_SECONDS = 180
_OFFER_CODE = re.compile(r"([A-F0-9]{32})-([1-9][0-9]*)\Z")
_SESSION_FIELDS = ("stage", "motive", "visit_kind", "exams", "exam_kind",
                   "selected_slot", "offer_snapshot")

_BOOKING_SQL = """CREATE TABLE IF NOT EXISTS nexus_family_pilot_bookings (
  clinic_id TEXT NOT NULL, slot_id TEXT NOT NULL,
  contact_digest TEXT NOT NULL, role TEXT NOT NULL,
  motive TEXT NOT NULL, visit_kind TEXT NOT NULL,
  exams TEXT NOT NULL, exam_kind TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY(clinic_id, slot_id),
  UNIQUE(clinic_id, contact_digest)
)"""
_EVENTS_SQL = """CREATE TABLE IF NOT EXISTS nexus_family_pilot_events (
  clinic_id TEXT NOT NULL, event_digest TEXT NOT NULL,
  sender_digest TEXT NOT NULL, reply_text TEXT NOT NULL,
  delivery_state TEXT NOT NULL DEFAULT 'queued'
   CHECK(delivery_state IN ('queued','attempted','accepted','unknown','none')),
  recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY(clinic_id,event_digest)
)"""
_META_STATUS_SQL = """CREATE TABLE IF NOT EXISTS nexus_family_pilot_meta_statuses (
  clinic_id TEXT NOT NULL, event_digest TEXT NOT NULL,
  provider_state TEXT NOT NULL
    CHECK(provider_state IN ('sent','delivered','read','failed')),
  recorded_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
  PRIMARY KEY(clinic_id,event_digest)
)"""


class NotPilotMessage(ValueError):
    """Use the existing sandbox receiver for unrelated owner test messages."""


def _digest(key: bytes, *parts: str) -> str:
    return hmac.new(key, "\0".join(parts).encode("utf-8"),
                    hashlib.sha256).hexdigest()


def _parse(raw: bytes, *, phone_id: str) -> dict:
    if phone_id != TEST_NUMBER:
        raise PermissionError("Only the Meta test phone")
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 256000:
        raise ValueError("Invalid webhook")
    env = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
    if type(env) is not dict or env.get("object") != "whatsapp_business_account":
        raise ValueError("Invalid envelope")
    entries = env.get("entry", [])
    if type(entries) is not list or len(entries) != 1:
        raise NotPilotMessage()
    changes = entries[0].get("changes", [])
    if type(changes) is not list or len(changes) != 1:
        raise NotPilotMessage()
    value = changes[0].get("value", {})
    if type(value) is not dict or value.get("metadata", {}).get("phone_number_id") != phone_id:
        raise PermissionError("Unexpected Meta recipient")
    messages = value.get("messages", [])
    statuses = value.get("statuses", [])
    if type(messages) is not list or type(statuses) is not list:
        raise ValueError("Invalid items")
    if len(messages) + len(statuses) != 1:
        raise NotPilotMessage()
    if statuses:
        status = statuses[0]
        recipient = status.get("recipient_id")
        if type(recipient) is not str or not PHONE.fullmatch(recipient):
            raise ValueError("Invalid status recipient")
        identity = status.get("id")
        if type(identity) is not str or not MESSAGE_ID.fullmatch(identity):
            raise ValueError("Invalid status message ID")
        if status.get("status") not in ("sent", "delivered", "read", "failed"):
            raise ValueError("Invalid status")
        return {"kind": "status", "sender": recipient,
                "provider_id": identity, "body": None,
                "status": status["status"]}
    event = messages[0]
    sender = event.get("from")
    provider_id = event.get("id")
    msg_type = event.get("type")
    body = None
    if msg_type == "text":
        body = event.get("text", {}).get("body")
    elif msg_type == "button":
        # Meta approved template quick-reply: the caption is returned as a
        # button message; use a fixed payload if present.
        button = event.get("button", {})
        if type(button) is dict:
            body = button.get("payload") or button.get("text")
    elif msg_type == "interactive":
        interaction = event.get("interactive", {})
        if type(interaction) is dict:
            chosen = interaction.get("button_reply", {})
            if type(chosen) is dict:
                body = chosen.get("id") or chosen.get("title")
    if (type(sender) is not str or not PHONE.fullmatch(sender)
            or type(provider_id) is not str or not MESSAGE_ID.fullmatch(provider_id)):
        raise ValueError("Invalid incoming identity")
    if type(body) is not str or len(body) > 200:
        raise ValueError("Only short fictional text or invite buttons supported")
    normalized = body.strip().upper()
    # Exact button labels and payloads; never treat generic questionnaire
    # answers ('1'/'2') as opt-in to receive WhatsApp replies.
    if normalized in ("SIM, PARTICIPO", "NEXUS_CONVITE_SIM", "NEXUS-INVITE-YES"):
        normalized = "ACEITO"
    elif normalized in ("NÃO, OBRIGADO", "NAO, OBRIGADO",
                        "NEXUS_CONVITE_NAO", "NEXUS-INVITE-NO"):
        normalized = "PARAR"
    return {"kind": "message", "sender": sender,
            "provider_id": provider_id, "body": normalized}


def _slots_available(cur, clinic_id: str) -> tuple[tuple[str,str], ...]:
    cur.execute("SELECT slot_id FROM nexus_family_pilot_bookings WHERE clinic_id=%s",
                (clinic_id,))
    filled = {r[0] for r in cur.fetchall()}
    return tuple((code, label) for code, label in SLOTS if code not in filled)


def _offer_now(cur) -> datetime:
    cur.execute("SELECT CLOCK_TIMESTAMP()")
    now = cur.fetchone()[0]
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise RuntimeError("Invalid offer clock")
    return now.astimezone(timezone.utc)


def _read_offer(session: dict, clinic: str, digest: str, now: datetime):
    """Fail closed for legacy, corrupt, foreign, expired or changed offers."""
    try:
        raw = session.get("offer_snapshot")
        if not isinstance(raw, str) or len(raw) > 8192:
            return None
        offer = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
        if (type(offer) is not dict or type(offer.get("v")) is not int
                or offer["v"] != 1 or offer.get("clinic") != clinic
                or offer.get("contact") != digest
                or not isinstance(offer.get("id"), str)
                or not re.fullmatch(r"[A-F0-9]{32}", offer["id"])):
            return None
        created = datetime.fromisoformat(offer["created"])
        expires = datetime.fromisoformat(offer["expires"])
        if (created.tzinfo is None or expires.tzinfo is None
                or not created <= now < expires
                or expires - created != timedelta(seconds=_OFFER_TTL_SECONDS)):
            return None
        options = offer["options"]
        if (type(options) is not list or not 1 <= len(options) <= len(SLOTS)
                or any(type(x) is not list or len(x) != 2
                       or any(type(v) is not str for v in x) for x in options)
                or len({x[0] for x in options}) != len(options)):
            return None
        return offer
    except (ValueError, TypeError, KeyError, OverflowError):
        return None


def _offer_code(offer: dict, index: int) -> str:
    return f"{offer['id']}-{index}"


def _menu(cur, clinic_id: str, contact_digest: str, session: dict) -> str:
    """Persist exactly the list rendered, before caller records its reply.

    UX change (inactive pilot): generation-bound codes, not bare numbers.
    Requires main team/Trinity approval before activation. This is not proof of delivery.
    """
    available = _slots_available(cur, clinic_id)
    now = _offer_now(cur)
    session.update(stage="slots", selected_slot=None, offer_snapshot=None)
    if available:
        offer = {"v": 1, "id": secrets.token_hex(16).upper(),
                 "clinic": clinic_id, "contact": contact_digest,
                 "created": now.isoformat(),
                 "expires": (now + timedelta(seconds=_OFFER_TTL_SECONDS)).isoformat(),
                 "options": [list(x) for x in available]}
        session["offer_snapshot"] = json.dumps(offer, separators=(",", ":"))
        response = ("SIMULACAO: escolha um horario ficticio pelo CODIGO: " +
                    "; ".join(f"{i}. {label} [" + _offer_code(offer, i) + "]"
                              for i, (_, label) in enumerate(available, 1)) +
                    ". Copie o codigo completo; numeros sozinhos nao selecionam. "
                    "Validade: 3 minutos. Depois confirme com o mesmo codigo.")
    else:
        response = "SIMULACAO: todos os horarios ficticios estao ocupados."
    _save_session(cur, clinic_id, contact_digest, session)
    return response


def _doctor_view(cur, clinic_id: str) -> str:
    cur.execute("""SELECT slot_id,role,motive,visit_kind,exams,exam_kind
                FROM nexus_family_pilot_bookings WHERE clinic_id=%s""",
                (clinic_id,))
    found = {x[0]: x[1:] for x in cur.fetchall()}
    lines = ["MEDICO - AGENDA FICTICIA NEXUS (somente leitura):"]
    for code, label in SLOTS:
        record = found.get(code)
        if not record:
            lines.append(f"{label}: LIVRE.")
        else:
            role,motive,visit_kind,exams,exam_kind = record
            detail = (exam_kind or exams)
            lines.append(f"{label}: {role} | motivo {motive} | "
                         f"{visit_kind} | exames {detail}.")
    lines.append("Nenhum agendamento clinico real foi realizado.")
    return "\n".join(lines)


def _get_session(cur, clinic_id: str, contact_digest: str) -> dict:
    cur.execute("""INSERT INTO nexus_family_pilot_sessions
        (clinic_id,contact_digest,stage) VALUES (%s,%s,'idle')
        ON CONFLICT DO NOTHING""", (clinic_id, contact_digest))
    cur.execute("""SELECT stage,motive,visit_kind,exams,exam_kind,selected_slot,offer_snapshot
        FROM nexus_family_pilot_sessions
        WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE""",
        (clinic_id, contact_digest))
    row = cur.fetchone()
    if not row or row[0] not in _STAGES:
        raise RuntimeError("Invalid simulation session")
    return dict(zip(_SESSION_FIELDS, row))


def _save_session(cur, clinic_id: str, contact_digest: str, session: dict):
    cur.execute("""UPDATE nexus_family_pilot_sessions
        SET stage=%s,motive=%s,visit_kind=%s,exams=%s,exam_kind=%s,selected_slot=%s,offer_snapshot=%s
        WHERE clinic_id=%s AND contact_digest=%s""",
        tuple(session[x] for x in _SESSION_FIELDS)
        + (clinic_id, contact_digest))


def _patient_turn(cur, clinic: str, digest: str, text: str,
                  *, enforce_window: bool = False) -> str:
    # Keep original pure fixture/smoke runs independent of scheduling.
    # Every REAL signed-pilot turn uses the database clock instead.
    if enforce_window:
        from .family_pilot_window import phase, phase_reply
        state = phase(cur, clinic, lock=True)
        if state != "open":
            return phase_reply(state)
    session = _get_session(cur, clinic, digest)
    phase = session["stage"]
    # Resolve only buttons from the current step. A tap on an older
    # questionnaire button must not silently answer another question.
    from .family_pilot_buttons import resolve_button_choice
    choice = resolve_button_choice(phase, text)
    if choice is None:
        return "Esse botao nao vale mais. Responda a pergunta atual."
    text = choice
    if text in ("PARAR", "STOP"):
        session.update(stage="stopped", selected_slot=None, offer_snapshot=None)
        _save_session(cur,clinic,digest,session)
        return "Simulacao encerrada. Nenhum agendamento real foi alterado."
    if phase == "booked":
        return "Ja existe um agendamento ficticio confirmado para voce."
    if text == "HUMANO":
        return ("Atendimento humano solicitado na simulacao. "
                "A recepcao real ainda nao foi notificada.")
    if text in ("REINICIAR", "NEXUS PILOTO") and phase != "booked":
        session.update(stage="motive",motive=None,visit_kind=None,exams=None,
                       exam_kind=None,selected_slot=None,offer_snapshot=None)
        _save_session(cur,clinic,digest,session)
        return ("BEM-VINDO A CLINICA FICTICIA. Motivo da consulta: "
                "1. Avaliacao; 2. Limpeza; 3. Revisao. "
                "Nao envie dados clinicos ou pessoais.")
    if phase == "idle" or phase == "stopped":
        return "Para comecar a SIMULACAO, envie NEXUS PILOTO."
    if phase == "motive":
        if text not in MOTIVE:
            return "Motivo ficticio: 1. Avaliacao; 2. Limpeza; 3. Revisao."
        session["motive"] = MOTIVE[text]
        session["stage"] = "visit"
        response = "E primeira consulta (1) ou retorno (2)?"
    elif phase == "visit":
        if text not in VISIT:
            return "Responda 1 para primeira consulta ou 2 para retorno."
        session["visit_kind"] = VISIT[text]
        session["stage"] = "exams"
        response = "Vai apresentar exames? 1. Sim; 2. Nao; 3. Nao sei."
    elif phase == "exams":
        if text not in EXAMS:
            return "Responda 1 para sim, 2 para nao ou 3 para nao sei."
        session["exams"] = EXAMS[text]
        session["stage"] = "exam_kind" if text == "1" else "slots"
        response = ("Qual exame ficticio? 1. Radiografia; 2. Tomografia; 3. Outro."
                    if text == "1" else _menu(cur, clinic, digest, session))
    elif phase == "exam_kind":
        if text not in EXAM_KIND:
            return "Exame ficticio: 1. Radiografia; 2. Tomografia; 3. Outro."
        session["exam_kind"] = EXAM_KIND[text]
        session["stage"] = "slots"
        response = _menu(cur, clinic, digest, session)
    elif phase == "slots":
        offer = _read_offer(session, clinic, digest, _offer_now(cur))
        if offer is None:
            return "Oferta vencida ou invalida. Escolha novamente. " + _menu(cur, clinic, digest, session)
        match = _OFFER_CODE.fullmatch(text)
        if not match or match[1] != offer["id"] or not 1 <= int(match[2]) <= len(offer["options"]):
            # Do not replace a valid offer on an unrelated/stale message.
            return "Use o CODIGO completo da oferta atual; numero ou codigo antigo nao seleciona."
        slot, label = offer["options"][int(match[2])-1]
        if (slot, label) not in SLOTS or (slot, label) not in _slots_available(cur, clinic):
            return "Esse horario mudou ou ficou indisponivel. Escolha novamente. " + _menu(cur, clinic, digest, session)
        session["selected_slot"] = slot
        session["stage"] = "confirm"
        # Deliberately not the legacy 'Voce escolheu' prefix: its static
        # NX_CONF buttons cannot bind a confirmation to an offer generation.
        response = (f"Selecao ficticia: {label}. Envie CONFIRMAR {text} "
                    "ou VOLTAR. Numero/CONFIRMAR sem codigo nao confirma.")
    elif phase == "confirm":
        if text == "VOLTAR":
            session["stage"] = "slots"
            session["selected_slot"] = None
            response = _menu(cur, clinic, digest, session)
        elif text.startswith("CONFIRMAR "):
            offer = _read_offer(session, clinic, digest, _offer_now(cur))
            if offer is None:
                return "Oferta vencida ou invalida. Escolha novamente. " + _menu(cur, clinic, digest, session)
            slot = session["selected_slot"]
            match = _OFFER_CODE.fullmatch(text[len("CONFIRMAR "):])
            if (not match or match[1] != offer["id"]
                    or not 1 <= int(match[2]) <= len(offer["options"])
                    or offer["options"][int(match[2])-1][0] != slot):
                return "Confirme com o mesmo CODIGO da selecao atual."
            chosen = tuple(offer["options"][int(match[2])-1])
            if chosen not in SLOTS or chosen not in _slots_available(cur, clinic):
                return "Esse horario mudou ou ficou indisponivel. Escolha novamente. " + _menu(cur, clinic, digest, session)
            # Recheck immediately before the INSERT: a slow conversation
            # starting at 04:59 must not reserve at 05:00 or later.
            if enforce_window:
                from .family_pilot_window import phase, phase_reply
                state = phase(cur,clinic,lock=True)
                if state != "open":
                    return phase_reply(state)
            slot = session["selected_slot"]
            if not slot or not all(session[x] for x in
                                   ("motive","visit_kind","exams")):
                raise RuntimeError("Incomplete fictional briefing")
            if enforce_window:
                # Clock verdict is evaluated by PostgreSQL in the SAME
                # statement which claims the slot, not just before it.
                # The server must never convert an expired window into a
                # successful booking even if earlier steps were in time.
                cur.execute("""INSERT INTO nexus_family_pilot_bookings
                    (clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams,exam_kind)
                    SELECT %s,%s,%s,c.role,%s,%s,%s,%s
                    FROM nexus_family_pilot_contacts AS c
                    JOIN nexus_family_pilot_window AS w ON w.clinic_id=c.clinic_id
                    WHERE c.clinic_id=%s AND c.contact_digest=%s
                      AND c.consent_confirmed=TRUE
                      AND c.role IN ('PAI','ESPOSA','MAE','IRMA')
                      AND CLOCK_TIMESTAMP() >= w.opens_at
                      AND CLOCK_TIMESTAMP() < w.closes_at
                      AND CLOCK_TIMESTAMP() < %s::timestamptz
                    ON CONFLICT DO NOTHING""",
                    (clinic,slot,digest,session["motive"],session["visit_kind"],
                     session["exams"],session["exam_kind"],clinic,digest,offer["expires"]))
            else:
                # Historical synthetic test only (never exposed to Meta).
                cur.execute("""INSERT INTO nexus_family_pilot_bookings
                    (clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams,exam_kind)
                    SELECT %s,%s,%s,role,%s,%s,%s,%s
                    FROM nexus_family_pilot_contacts
                    WHERE clinic_id=%s AND contact_digest=%s
                      AND CLOCK_TIMESTAMP() < %s::timestamptz
                    ON CONFLICT DO NOTHING""",
                    (clinic,slot,digest,session["motive"],session["visit_kind"],
                     session["exams"],session["exam_kind"],clinic,digest,offer["expires"]))
            if cur.rowcount == 1:
                session["stage"] = "booked"
                response = ("SIMULACAO CONFIRMADA! Sua vaga ficticia foi reservada. "
                            "Nenhuma consulta real foi marcada.")
            elif enforce_window and (state := phase(cur,clinic,lock=True)) != "open":
                # The five-minute window elapsed DURING confirmation.
                # Retain no booking and do not mistake this for slot contention.
                return phase_reply(state)
            else:
                session["stage"] = "slots"
                session["selected_slot"] = None
                response = "A vaga nao foi reservada (indisponivel ou prazo encerrado). Escolha novamente. " + _menu(cur, clinic, digest, session)
        else:
            return "Envie CONFIRMAR seguido do CODIGO da selecao atual, ou VOLTAR."
    else:
        raise RuntimeError("Unknown fictional phase")
    _save_session(cur,clinic,digest,session)
    return response


def ingest_pilot_message(raw: bytes, *, clinic_id: str, digest_key: bytes,
                         test_phone_number_id: str, dsn: str) -> dict:
    """Verified signature/route must already have been checked by caller.

    The returning sender is ephemeral, used by a separate opt-in sender
    module only after a DB claim and explicit feature gates.
    """
    if (not isinstance(clinic_id,str) or not clinic_id or
            not isinstance(digest_key,bytes) or len(digest_key) < 32 or
            not isinstance(dsn,str) or not dsn.startswith(("postgresql://","postgres://"))):
        raise ValueError("Missing pilot configuration")
    event = _parse(raw, phone_id=test_phone_number_id)
    sender_digest = _digest(digest_key, "family_contact", clinic_id, event["sender"])
    event_digest = _digest(digest_key, "family_pilot_event", clinic_id,
                           event["kind"], event["provider_id"],
                           event.get("status", ""))
    import psycopg
    from .family_pilot_window import bootstrap, phase, phase_reply

    with psycopg.connect(dsn, connect_timeout=5,
            options="-c statement_timeout=5000 -c lock_timeout=2000") as conn:
        with conn.cursor() as cur:
            cur.execute(_SESSION_SQL)
            cur.execute(_BOOKING_SQL)
            cur.execute(_EVENTS_SQL)
            cur.execute(_META_STATUS_SQL)
            bootstrap(cur)
            from .family_pilot_receipts import install_schema, record_verified_receipt
            install_schema(cur)
            cur.execute("""SELECT role,consent_confirmed FROM nexus_family_pilot_contacts
                WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE""",
                (clinic_id, sender_digest))
            participant = cur.fetchone()
            if participant is None:
                raise NotPilotMessage()
            role, consent = participant
            receipt=None
            if event["kind"] == "status":
                # Do this before legacy event deduplication: a redelivered old
                # status can now reconcile with a newly persisted send binding.
                receipt=record_verified_receipt(cur,
                    provider_state=event["status"], clinic_id=clinic_id,
                    phone_id=test_phone_number_id, sender_digest=sender_digest,
                    provider_id=event["provider_id"], digest_key=digest_key)
            cur.execute("""SELECT reply_text FROM nexus_family_pilot_events
                WHERE clinic_id=%s AND event_digest=%s""", (clinic_id,event_digest))
            duplicate = cur.fetchone()
            if duplicate:
                return {"ack_authorized": True, "new": False,
                        "sender": None, "event_digest": event_digest,
                        "reply": None, "kind": event["kind"], "receipt": receipt}
            outcome = "prompt"
            if event["kind"] == "status":
                reply = ""
                outcome = "delivery_status"
                # Retain legacy aggregate evidence alongside the durable
                # outgoing-reply correlation in this same transaction.
                cur.execute("""INSERT INTO nexus_family_pilot_meta_statuses
                    (clinic_id,event_digest,provider_state)
                    VALUES(%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (clinic_id,event_digest,event["status"]))
            elif event["body"] == "PARAR":
                cur.execute("""UPDATE nexus_family_pilot_contacts
                    SET consent_confirmed=FALSE
                    WHERE clinic_id=%s AND contact_digest=%s""",
                    (clinic_id,sender_digest))
                # Consent revoked: no message may be queued or sent.
                reply = ""
                outcome = "opted_out"
            elif not consent:
                if event["body"] == "ACEITO":
                    cur.execute("""UPDATE nexus_family_pilot_contacts
                        SET consent_confirmed=TRUE
                        WHERE clinic_id=%s AND contact_digest=%s""",
                        (clinic_id,sender_digest))
                    if role == "MEDICO":
                        reply = _doctor_view(cur,clinic_id)
                    else:
                        from .family_pilot_window import phase, phase_reply
                        state = phase(cur,clinic_id)
                        if state == "open":
                            reply = _patient_turn(cur,clinic_id,sender_digest,
                                                  "NEXUS PILOTO",enforce_window=True)
                        else:
                            reply = ("Obrigado por aceitar o convite NEXUS! "
                                     "O teste ficticio ainda nao esta aberto. "
                                     "A data e o horario serao divulgados depois. "
                                     "Nenhuma consulta real sera agendada. "
                                     "Quando abrir, envie NEXUS PILOTO. "
                                     "Para sair, envie PARAR.")
                    outcome = "consented"
                else:
                    # Do not queue responses to a person who has not yet
                    # explicitly opted in. Instructions to type ACEITO are
                    # communicated beforehand by the family organizer.
                    reply = ""
                    outcome = "waiting_consent"
            elif role == "MEDICO":
                if event["body"] in ("AGENDA","RESUMO","NEXUS MEDICO"):
                    reply = _doctor_view(cur,clinic_id)
                    outcome = "doctor_view"
                else:
                    reply = "Medico de teste: envie AGENDA ou RESUMO (somente leitura)."
            else:
                reply = _patient_turn(cur,clinic_id,sender_digest,event["body"],
                                      enforce_window=True)
                if reply.startswith("O desafio ainda nao abriu"):
                    outcome = "before_open"
                elif reply.startswith("DESAFIO ENCERRADO"):
                    outcome = "after_close"
                elif reply.startswith("SIMULACAO CONFIRMADA"):
                    outcome = "confirmed"
                elif reply.startswith("Outro participante"):
                    outcome = "slot_conflict"
            cur.execute("""INSERT INTO nexus_family_pilot_audit
                (clinic_id,event_digest,role,event_kind,outcome)
                VALUES (%s,%s,%s,%s,%s)""",
                (clinic_id,event_digest,role,
                 "status" if event["kind"]=="status" else
                 ("doctor" if role=="MEDICO" else "patient"),outcome))
            cur.execute("""INSERT INTO nexus_family_pilot_events
                (clinic_id,event_digest,sender_digest,reply_text,delivery_state)
                VALUES(%s,%s,%s,%s,%s)""",
                (clinic_id,event_digest,sender_digest,reply,
                 "queued" if reply else "none"))
    return {"ack_authorized": True, "new": True,
            "sender": event["sender"] if reply else None,
            "event_digest": event_digest, "reply": reply or None,
            "kind": event["kind"], "real_booking": False, "receipt": receipt}

