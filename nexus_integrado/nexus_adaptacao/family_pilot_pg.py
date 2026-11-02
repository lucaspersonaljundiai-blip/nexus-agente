"""PostgreSQL-backed fictional WhatsApp family booking pilot (NO TRANSPORT).

Four enrolled family testers share one transactional, fictional timetable.
A separately enrolled doctor can query a read-only summary. Registration is
through family_contacts_pg, including one-way HMAC contact digests. This
module accepts ONLY signed Meta events already validated by the WSGI layer;
it never transmits anything or changes Google Calendar, medical records,
billing, or real appointments.

Questionnaire replies use fixed numeric choices; slot decisions use offer-bound
interactive IDs, never visible copy/paste codes. Arbitrary clinical narratives are neither recorded nor forwarded. Every WhatsApp event is deduplicated
before returning HTTP acknowledgment. Roles require individual opt-in.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from contextlib import ExitStack, contextmanager
from dataclasses import replace
import sys
from datetime import date, datetime, timedelta, timezone

from .integration_envelope import _reject_duplicate_json_fields
from .family_pilot_schema import schema_boundary, require_runtime_schema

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
# No approved default: the caller must supply an operationally approved TTL.
# This technical ceiling is not an approved business validity period.
_MAX_OFFER_TTL_SECONDS = 86400
_INTERACTIVE_ID = re.compile(r"NXS1\.[0-9a-f]{64}\Z")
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
  sender_digest TEXT NOT NULL, reply_text TEXT NOT NULL, reply_payload JSONB,
  delivery_state TEXT NOT NULL DEFAULT 'queued'
   CHECK(delivery_state IN ('queued','attempted','accepted','unknown','none')),
  recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY(clinic_id,event_digest)
)"""
# Specification only; no request path executes this ALTER statement.
_REPLY_SCHEMA_UPGRADE_SQL = """ALTER TABLE nexus_family_pilot_events
    ADD COLUMN IF NOT EXISTS reply_payload JSONB"""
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
        interaction = event.get("interactive")
        if type(interaction) is not dict:
            raise ValueError("Invalid interactive reply")
        reply_kind = interaction.get("type")
        if reply_kind not in ("list_reply", "button_reply"):
            raise ValueError("Unsupported interactive reply")
        other = "button_reply" if reply_kind == "list_reply" else "list_reply"
        chosen = interaction.get(reply_kind)
        if other in interaction or type(chosen) is not dict:
            raise ValueError("Mixed interactive reply")
        # A title is user-facing presentation, NEVER an authenticated choice ID.
        body = chosen.get("id")
        if type(body) is not str or not body or len(body) > 200:
            raise ValueError("Missing interactive choice ID")
    if (type(sender) is not str or not PHONE.fullmatch(sender)
            or type(provider_id) is not str or not MESSAGE_ID.fullmatch(provider_id)):
        raise ValueError("Invalid incoming identity")
    if type(body) is not str or len(body) > 200:
        raise ValueError("Only short fictional text or invite buttons supported")
    # Preserve opaque interactive IDs exactly (case and bytes), while keeping
    # the historical explicit invite/control allowlist. Titles never enter here.
    input_kind = reply_kind if msg_type == "interactive" else msg_type
    normalized = body if msg_type == "interactive" else body.strip().upper()
    control = body.strip().upper()
    if input_kind != "list_reply":
        if control in ("SIM, PARTICIPO", "NEXUS_CONVITE_SIM", "NEXUS-INVITE-YES"):
            normalized = "ACEITO"
        elif control in ("NÃO, OBRIGADO", "NAO, OBRIGADO",
                         "NEXUS_CONVITE_NAO", "NEXUS-INVITE-NO", "PARAR", "STOP"):
            # STOP is deliberately routed to the existing consent-revocation
            # branch, not just session termination (separately reviewed change).
            normalized = "PARAR"
    return {"kind": "message", "sender": sender,
            "provider_id": provider_id, "body": normalized, "input_kind": input_kind,
            **({'provider_timestamp':event['timestamp']}if 'timestamp'in event else {})}


def _slots_available(cur, clinic_id: str) -> tuple[tuple[str,str], ...]:
    cur.execute("SELECT slot_id FROM nexus_family_pilot_bookings WHERE clinic_id=%s",
                (clinic_id,))
    filled = {r[0] for r in cur.fetchall()}
    return tuple((code, label) for code, label in SLOTS if code not in filled)


def _calendar_options(cur, clinic, digest, calendar):
    """Trusted host scope: options(cur) -> ((label, BookingBinding), ...).

    Mapping must come from persisted approved Google availability, with stable
    CREATE identities and exact calendar/professional/unit/aware dates. The
    scope holds the host's SHARED occupancy authority until ingest commits;
    check(cur,binding) validates that source, consent and current occupation.
    Neither callback may perform network I/O inside this SQL transaction.
    This dependency is deliberately not constructed from webhook/env fields.
    """
    from .family_calendar_write_pg import _encode, CalendarJournalRejected
    result = []
    for label, template in calendar.options(cur):
        raw = _encode(template)
        if (template.intent.clinic_id != clinic or template.contact_digest != digest
                or template.source_event_digest != '0' * 64
                or template.offer_sha256 != '0' * 64
                or type(label) is not str or not 1 <= len(label) <= 72
                or calendar.check(cur, template) is not True):
            raise CalendarJournalRejected('Approved persisted Google mapping required')
        result.append((template.slot_id, label, raw))
        if len(result) > 5:
            raise CalendarJournalRejected('Too many mapped slots')
    if len({x[0] for x in result}) != len(result):
        raise CalendarJournalRejected('Duplicate mapped slot')
    return tuple(result)


@contextmanager
def _calendar_scope(provider, clinic, digest):
    """Release host authority after commit/rollback without suppressing errors.

    An injected manager's truthy __exit__ must never turn an ingest/commit
    failure into an authorized webhook ACK. Cleanup exceptions also propagate.
    """
    manager = provider(clinic, digest)
    calendar = manager.__enter__()
    try:
        yield calendar
    finally:
        manager.__exit__(*sys.exc_info())  # deliberately ignore suppression result


def _calendar_binding(cur, clinic, digest, offer, slot, event_digest, calendar, *, final=False):
    from .family_calendar_write_pg import _decode, _canonical, CalendarJournalRejected
    current = _calendar_options(cur, clinic, digest, calendar)
    option = next((x for x in current if x[0] == slot), None)
    if (not option or offer.get('calendar_bindings', {}).get(slot) != option[2]
            or [slot, option[1]] not in offer['options']):
        raise CalendarJournalRejected('Persisted offer mapping changed')
    if final and getattr(calendar,'episodes_enabled',False):
        from .family_calendar_write_pg import finalize_episode
        return finalize_episode(_decode(option[2]),event_digest=event_digest,
            offer_sha256=hashlib.sha256(_canonical(offer).encode()).hexdigest())
    return replace(_decode(option[2]), source_event_digest=event_digest,
                   offer_sha256=hashlib.sha256(_canonical(offer).encode()).hexdigest())


def _offer_now(cur) -> datetime:
    cur.execute("SELECT CLOCK_TIMESTAMP()")
    now = cur.fetchone()[0]
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise RuntimeError("Invalid offer clock")
    return now.astimezone(timezone.utc)


def _post_insert_deadline(cur, clinic: str, offer: dict, *, enforce_window: bool) -> str:
    """Recheck persisted deadlines AFTER INSERT has returned from any wait.

    This is a post-INSERT decision point, NOT a guarantee through COMMIT.
    The caller owns the transaction and rolls back only the booking savepoint.
    """
    window = None
    if enforce_window:
        cur.execute("""SELECT opens_at,closes_at FROM nexus_family_pilot_window
            WHERE clinic_id=%s FOR SHARE""", (clinic,))
        window = cur.fetchone()
        if window is None:
            return "unscheduled"
    # Read the clock last, after acquiring any window lock as well.
    now = _offer_now(cur)
    if window is not None:
        if now < window[0]:
            return "waiting"
        if now >= window[1]:
            return "closed"
        if datetime.fromisoformat(offer["created"]) < window[0]:
            return "offer_expired"
    if not datetime.fromisoformat(offer["created"]) <= now < datetime.fromisoformat(offer["expires"]):
        return "offer_expired"
    return "open"


def _offer_matches_current_window(cur, clinic: str, offer: dict) -> bool:
    """An old round's offer cannot authorize selection in a new round."""
    cur.execute("SELECT opens_at,closes_at FROM nexus_family_pilot_window "
                "WHERE clinic_id=%s FOR SHARE", (clinic,))
    row = cur.fetchone()
    return row is not None and row[0] <= datetime.fromisoformat(offer["created"]) < row[1]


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
                or type(offer.get("ttl_seconds")) is not int
                or not 1 <= offer["ttl_seconds"] <= _MAX_OFFER_TTL_SECONDS
                or expires - created != timedelta(seconds=offer["ttl_seconds"])):
            return None
        options = offer["options"]
        if (type(options) is not list or not 1 <= len(options) <= len(SLOTS)
                or any(type(x) is not list or len(x) != 2
                       or any(type(v) is not str for v in x) for x in options)
                or len({x[0] for x in options}) != len(options)):
            return None
        preference = offer.get('preference')
        if preference is not None:
            if type(preference) is not dict or preference.get('step') not in ('mode','day','time','slots'):
                return None
            step = preference['step']
            choices = offer.get('preference_choices')
            if step != 'slots':
                if set(preference) != {'step'} or type(choices) is not list or not 1 <= len(choices) <= 5:
                    return None
                if any(type(x) is not list or len(x) != 2 or any(type(v) is not str for v in x) for x in choices):
                    return None
                if len({x[0] for x in choices}) != len(choices):
                    return None
                if step == 'mode' and choices != [['day','Escolher dia'],['time','Escolher horário'],['any','Sem preferência']]:
                    return None
                if step == 'day' and any(date.fromisoformat(x[0]).isoformat() != x[0] for x in choices):
                    return None
                if step == 'time' and any(not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]',x[0]) for x in choices):
                    return None
            else:
                mode = preference.get('mode')
                if choices is not None or mode not in ('any','day','time'):
                    return None
                if mode == 'any':
                    if set(preference) != {'step','mode'}: return None
                elif set(preference) != {'step','mode','value'} or type(preference['value']) is not str:
                    return None
                elif mode == 'day' and date.fromisoformat(preference['value']).isoformat() != preference['value']:
                    return None
                elif mode == 'time' and not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]',preference['value']):
                    return None
            if offer['ttl_seconds'] > 300 or type(offer.get('calendar_bindings')) is not dict:
                return None
        elif 'preference_choices' in offer:
            return None
        return offer
    except (ValueError, TypeError, KeyError, OverflowError):
        return None


def _offer_code(offer: dict, slot: str, action: str, digest_key: bytes) -> str:
    """Opaque ID bound to identity, generation, slot, expiry and action."""
    if not isinstance(digest_key, bytes) or len(digest_key) < 32:
        raise ValueError("Missing offer digest key")
    if action not in ("select", "confirm", "back", "preference"):
        raise ValueError("Invalid offer action")
    return "NXS1." + _digest(digest_key, "family_offer_action_v1", offer["clinic"],
        offer["contact"], offer["id"], str(offer["v"]), slot, action, offer["expires"])


def _validate_offer_configuration(offer_ttl_seconds, digest_key):
    if (type(offer_ttl_seconds) is not int
            or not 1 <= offer_ttl_seconds <= _MAX_OFFER_TTL_SECONDS):
        raise ValueError("Explicit approved offer validity required")
    if not isinstance(digest_key, bytes) or len(digest_key) < 32:
        raise ValueError("Missing offer digest key")


def _menu(cur, clinic_id: str, contact_digest: str, session: dict, *,
          offer_ttl_seconds, digest_key: bytes, reply_plan: dict, notice: str = "",
          _calendar=None, _preference=None) -> str:
    """Persist the offered order; IDs go ONLY in the outbound payload.

    UX still requires main team/Trinity approval. This is not proof of delivery.
    """
    _validate_offer_configuration(offer_ttl_seconds, digest_key)
    mapped = _calendar_options(cur, clinic_id, contact_digest, _calendar) if _calendar is not None else ()
    available = tuple((x[0], x[1]) for x in mapped) if _calendar is not None else _slots_available(cur, clinic_id)
    preference = None
    choices = None
    if _calendar is not None:
        from .family_calendar_write_pg import _decode
        from .preference_polls import preference_values, matches_preference
        preference = _preference or {"step": "mode"}
        step = preference['step']
        if step == 'mode':
            choices = (('day', 'Escolher dia'), ('time', 'Escolher horário'),
                       ('any', 'Sem preferência'))
        elif step in ('day', 'time'):
            choices = preference_values((_decode(x[2]).intent.start for x in mapped), mode=step)
        elif step == 'slots':
            mode, value = preference.get('mode'), preference.get('value')
            if mode not in ('any', 'day', 'time') or (mode == 'any' and value is not None):
                raise ValueError('Invalid preference')
            day = date.fromisoformat(value) if mode == 'day' else None
            clock = value if mode == 'time' else None
            mapped = tuple(x for x in mapped if matches_preference(_decode(x[2]).intent.start,
                                                                   day=day, time=clock))
            available = tuple((x[0], x[1]) for x in mapped)
        else:
            raise ValueError('Invalid preference step')
        # Preference is not a two-hour permission or a booking lease.
        offer_ttl_seconds = min(offer_ttl_seconds, 300)
    now = _offer_now(cur)
    session.update(stage="slots", selected_slot=None, offer_snapshot=None)
    if available:
        offer = {"v": 1, "id": secrets.token_hex(16).upper(),
                 "clinic": clinic_id, "contact": contact_digest,
                 "created": now.isoformat(), "ttl_seconds": offer_ttl_seconds,
                 "expires": (now + timedelta(seconds=offer_ttl_seconds)).isoformat(),
                 "options": [list(x) for x in available]}
        if _calendar is not None:
            offer['calendar_bindings'] = {x[0]: x[2] for x in mapped}
            offer['preference'] = preference
            if choices is not None:
                offer['preference_choices'] = [list(x) for x in choices]
        session["offer_snapshot"] = json.dumps(offer, separators=(",", ":"))
        if _calendar is not None and len(session['offer_snapshot']) > 8192:
            raise ValueError('Mapped offer exceeds snapshot limit')
        response = notice + "SIMULACAO: escolha um horario ficticio no menu."
        if _calendar is not None:
            response = notice + 'Escolha um horario de teste na agenda aprovada. A reserva ainda nao esta confirmada.'
            if choices is not None:
                response = notice + {'mode': 'Há algum dia ou horário melhor para você?',
                    'day': 'Qual dia é melhor para você?', 'time': 'Qual horário é melhor para você?'}[preference['step']]
        from .family_pilot_buttons import build_slot_menu
        reply_plan.update(build_slot_menu(response, tuple(
            (_offer_code(offer, 'preference:' + preference['step'] + ':' + slot,
                         "preference", digest_key) if choices is not None else
             _offer_code(offer, slot, "select", digest_key), label)
            for slot, label in (choices if choices is not None else available))))
    else:
        response = notice + "SIMULACAO: todos os horarios ficticios estao ocupados."
        if _calendar is not None:
            response = notice + 'Nenhum horario aprovado disponivel. Nenhum agendamento confirmado.'
    if _calendar is not None and not available and preference['step'] == 'slots':
        return _menu(cur, clinic_id, contact_digest, session,
            offer_ttl_seconds=offer_ttl_seconds, digest_key=digest_key,
            reply_plan=reply_plan, notice='Não há vagas para essa preferência. Escolha outra. ',
            _calendar=_calendar, _preference={'step': 'mode'})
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


def _claim_confirmed_booking(cur, *, clinic, digest, session, slot, offer, binding,
                             calendar, enforce_window, capture_confirmation,
                             confirmation_event_digest):
    """Shared normal/waitlist claim. Caller owns authenticated input and transaction.

    No provider IO or success reply; provenance, episode admission and deadline
    verdict stay on the caller's cursor. Any later journal error rolls all back.
    """
    cur.execute("SAVEPOINT nexus_family_slot_claim")
    deadline = None
    try:
        if enforce_window:
            # Clock verdict is evaluated by PostgreSQL in the SAME
            # statement which claims the slot, not just before it.
            # A post-INSERT check below also handles elapsed time during
            # uniqueness waits; real PostgreSQL acceptance remains pending.
            # Capture validated structure in canonical TEXT, not raw
            # webhook bytes and not JSONB byte-preservation claims.
            extra_columns = ",confirmation_event_digest,confirmation_offer_snapshot" if capture_confirmation else ""
            extra_values = ",%s,%s" if capture_confirmation else ""
            provenance = ((confirmation_event_digest,
                json.dumps(offer, sort_keys=True, separators=(",", ":"), ensure_ascii=True))
                if capture_confirmation else ())
            if binding is not None and binding.episode_id is not None:
                if calendar.admit_episode(cur,binding) is not True:
                    raise PermissionError('New episode admission required')
                extra_columns += ',episode_id'
                extra_values += ',%s'
                provenance += (binding.episode_id,)
            cur.execute(f"""INSERT INTO nexus_family_pilot_bookings
                (clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams,exam_kind{extra_columns})
                SELECT %s,%s,%s,c.role,%s,%s,%s,%s{extra_values}
                FROM nexus_family_pilot_contacts AS c
                JOIN nexus_family_pilot_window AS w ON w.clinic_id=c.clinic_id
                WHERE c.clinic_id=%s AND c.contact_digest=%s
                  AND c.consent_confirmed=TRUE
                  AND c.role IN ('PAI','ESPOSA','MAE','IRMA')
                  AND %s::timestamptz >= w.opens_at
                  AND CLOCK_TIMESTAMP() >= w.opens_at
                  AND CLOCK_TIMESTAMP() < w.closes_at
                  AND CLOCK_TIMESTAMP() < %s::timestamptz
                ON CONFLICT DO NOTHING""",
                (clinic,slot,digest,session["motive"],session["visit_kind"],
                 session["exams"],session["exam_kind"]) + provenance +
                (clinic,digest,offer["created"],offer["expires"]))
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
        inserted = cur.rowcount == 1
        if inserted:
            deadline = _post_insert_deadline(cur, clinic, offer,
                                            enforce_window=enforce_window)
            if deadline != "open":
                cur.execute("ROLLBACK TO SAVEPOINT nexus_family_slot_claim")
                inserted = False
    except Exception:
        # Restore the caller's transaction before propagating failure.
        # No session/outbox confirmation was written inside this scope.
        cur.execute("ROLLBACK TO SAVEPOINT nexus_family_slot_claim")
        cur.execute("RELEASE SAVEPOINT nexus_family_slot_claim")
        raise
    cur.execute("RELEASE SAVEPOINT nexus_family_slot_claim")
    return inserted, deadline


def _stage_waitlist_confirmation(cur, *, confirmation, clinic, digest, event_digest,
                                 calendar, pending):
    """Only the concrete handoff's authenticated v2 result reaches this seam."""
    from .family_waitlist_handoff_pg import BookingConfirmation
    from .family_calendar_write_pg import finalize_episode, _canonical
    if (type(confirmation) is not BookingConfirmation or calendar is None
            or getattr(calendar, 'episodes_enabled', False) is not True
            or confirmation.source_event_digest != event_digest):
        raise PermissionError('Explicit versioned booking confirmation required')
    offer = json.loads(confirmation.offer_snapshot)
    source = offer.get('waitlist_source', {})
    if (source.get('version') != 2 or source.get('purpose') != 'booking_confirmation'
            or source.get('acceptance_event') != event_digest
            or offer.get('clinic') != clinic or offer.get('contact') != digest
            or confirmation.binding.contact_digest != digest
            or confirmation.binding.intent.clinic_id != clinic):
        raise PermissionError('Waitlist booking source mismatch')
    session = _get_session(cur, clinic, digest)
    if (session['stage'] != 'slots' or session['selected_slot'] is not None
            or not all(session[x] for x in ('motive', 'visit_kind', 'exams'))):
        raise PermissionError('Unchanged completed questionnaire required')
    binding = finalize_episode(confirmation.binding, event_digest=event_digest,
        offer_sha256=hashlib.sha256(_canonical(offer).encode()).hexdigest())
    # Persist the actual first-click origin, never synthesize a selection event.
    calendar.record_selection(cur, offer, binding.slot_id,
                              confirmation.selection_event, confirmation.selected_at)
    if calendar.revalidate_selection(cur, binding, offer) is not True:
        raise PermissionError('Post-selection READ required')
    inserted, deadline = _claim_confirmed_booking(cur, clinic=clinic, digest=digest,
        session=session, slot=binding.slot_id, offer=offer, binding=binding,
        calendar=calendar, enforce_window=True, capture_confirmation=True,
        confirmation_event_digest=event_digest)
    if not inserted or deadline != 'open':
        raise PermissionError('Waitlist booking unavailable or expired')
    session.update(stage='booked', selected_slot=binding.slot_id,
                   offer_snapshot=_canonical(offer))
    _save_session(cur, clinic, digest, session)
    pending.update(binding=binding, offer_expires=offer['expires'])


def _patient_turn(cur, clinic: str, digest: str, text: str,
                  *, enforce_window: bool = False, offer_ttl_seconds=None,
                  digest_key: bytes | None = None, input_kind: str = "text",
                  reply_plan: dict | None = None, capture_confirmation: bool = False,
                  _confirmation_event_digest: str | None = None,
                  _calendar=None, _calendar_pending=None, _calendar_selected=None,
                  _cancel=None, _cancel_pending=None) -> str:
    # The supported caller supplies this locator from the trusted ingest path.
    # Shape/context checks do NOT authenticate arbitrary Python callers; host
    # HMAC verification remains required. Missing event IDs are never invented.
    if type(capture_confirmation) is not bool or (capture_confirmation and (
            enforce_window is not True or type(_confirmation_event_digest) is not str
            or re.fullmatch(r"[0-9a-f]{64}", _confirmation_event_digest) is None)):
        raise ValueError("Confirmation source unavailable")
    if reply_plan is None:
        reply_plan = {}
    else:
        reply_plan.clear()
    if _calendar is not None and (not capture_confirmation or type(_calendar_pending) is not dict):
        raise ValueError('Calendar requires held confirmation provenance')
    # Keep original pure fixture/smoke runs independent of scheduling.
    # Every REAL signed-pilot turn uses the database clock instead.
    if enforce_window:
        from .family_pilot_window import phase, phase_reply
        state = phase(cur, clinic, lock=True)
        if state != "open":
            return phase_reply(state)
    session = _get_session(cur, clinic, digest)
    phase = session["stage"]
    if (phase=='booked' and _calendar is not None
            and getattr(_calendar,'episodes_enabled',False) and input_kind=='text'
            and text in ('REINICIAR','NEXUS PILOTO')):
        # Explicit new conversation, never a replay/button or waitlist consent.
        # Shared resource lock already precedes the patient/session row lock.
        _calendar.require_released_predecessors(cur)
        session.update(stage='idle',selected_slot=None,offer_snapshot=None)
        phase='idle'
    if phase=='booked' and _cancel is not None:
        reply=_cancel.turn(cur,scope=_calendar,clinic=clinic,contact=digest,text=text,
            input_kind=input_kind,event_digest=_confirmation_event_digest,digest_key=digest_key,
            reply_plan=reply_plan,pending=_cancel_pending)
        if reply is not None:return reply
    # Booking help is not consent revocation and must not imply a Calendar
    # change or an automatic human handoff. Only explicit text commands apply.
    if (phase == 'booked' and input_kind == 'text'
            and text in ('CANCELAR', 'REMARCAR', 'HUMANO')):
        return ('Cancelamento e remarcacao nao estao disponiveis neste canal. '
                'Nenhum agendamento foi alterado. Para ajuda, solicite atendimento ao responsavel pelo teste; '
                'ele nao foi notificado automaticamente.')
    if _calendar is not None and phase == 'booked':
        # Never promote a historical fictional reservation or echo confirmation.
        return 'Solicitacao ja registrada. Aguarde o resultado; nenhuma nova confirmacao foi emitida.'
    def fresh_menu(notice=""):
        return _menu(cur, clinic, digest, session,
                     offer_ttl_seconds=offer_ttl_seconds, digest_key=digest_key,
                     reply_plan=reply_plan, notice=notice, _calendar=_calendar)
    # Resolve only buttons from the current step. A tap on an older
    # questionnaire button must not silently answer another question.
    from .family_pilot_buttons import resolve_button_choice
    if text.startswith("NX_") and input_kind != "button_reply":
        return "Use os botoes da pergunta atual."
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
                    if text == "1" else fresh_menu())
    elif phase == "exam_kind":
        if text not in EXAM_KIND:
            return "Exame ficticio: 1. Radiografia; 2. Tomografia; 3. Outro."
        session["exam_kind"] = EXAM_KIND[text]
        session["stage"] = "slots"
        response = fresh_menu()
    elif phase == "slots":
        _validate_offer_configuration(offer_ttl_seconds, digest_key)
        offer = _read_offer(session, clinic, digest, _offer_now(cur))
        if offer is not None and enforce_window and not _offer_matches_current_window(cur, clinic, offer):
            offer = None
        if offer is None:
            return fresh_menu('Esta oferta venceu. Escolha novamente. ')
        if input_kind not in ("list_reply", "button_reply") or not _INTERACTIVE_ID.fullmatch(text):
            return "Escolha pelo menu de horarios. Se precisar de ajuda, contate a recepcao por outro canal."
        preference = offer.get('preference')
        if preference is not None and preference['step'] != 'slots':
            if _calendar is None:
                raise ValueError('Preference requires approved calendar')
            step = preference['step']
            value = next((x[0] for x in offer['preference_choices'] if hmac.compare_digest(
                text, _offer_code(offer, 'preference:' + step + ':' + x[0], 'preference', digest_key))), None)
            if value is None:
                return fresh_menu('Esse menu nao e mais valido. Escolha novamente. ')
            # Rebuild exclusively from fresh authoritative availability; the old
            # snapshot/HMAC authenticates the preference, never a reservation.
            following = ({'step': value} if value in ('day', 'time') else
                         {'step': 'slots', 'mode': 'any'}) if step == 'mode' else {
                         'step': 'slots', 'mode': step, 'value': value}
            return _menu(cur, clinic, digest, session, offer_ttl_seconds=offer_ttl_seconds,
                digest_key=digest_key, reply_plan=reply_plan, _calendar=_calendar,
                _preference=following)
        chosen = next((tuple(option) for option in offer["options"]
            if hmac.compare_digest(text, _offer_code(offer, option[0], "select", digest_key))), None)
        if chosen is None:
            return fresh_menu('Esse menu nao e mais valido. Escolha novamente. ')
        slot, label = chosen
        if _calendar is not None:
            _calendar_binding(cur, clinic, digest, offer, slot, _confirmation_event_digest, _calendar)
            selected_at = _offer_now(cur)
            _calendar.record_selection(cur,offer,slot,_confirmation_event_digest,selected_at)
            if _calendar_selected is not None:
                _calendar_selected.update(clinic=clinic,contact=digest,offer=offer['id'],event=_confirmation_event_digest)
            offer['selected_at'] = selected_at.isoformat()
            session['offer_snapshot'] = json.dumps(offer,sort_keys=True,separators=(',',':'),ensure_ascii=True)
        elif chosen not in SLOTS or chosen not in _slots_available(cur, clinic):
            return fresh_menu('Esse horario mudou ou ficou indisponivel. Escolha novamente. ')
        session["selected_slot"] = slot
        session["stage"] = "confirm"
        response = f"SIMULACAO: confirmar {label}?"
        if _calendar is not None:
            response = f'Solicitar reserva de teste para {label}? A confirmacao depende da agenda.'
        from .family_pilot_buttons import build_slot_confirmation
        reply_plan.update(build_slot_confirmation(response,
            _offer_code(offer, slot, "confirm", digest_key),
            _offer_code(offer, slot, "back", digest_key)))
    elif phase == "confirm":
        _validate_offer_configuration(offer_ttl_seconds, digest_key)
        offer = _read_offer(session, clinic, digest, _offer_now(cur))
        if offer is not None and enforce_window and not _offer_matches_current_window(cur, clinic, offer):
            offer = None
        if offer is None:
            return fresh_menu('Esta oferta venceu. Escolha novamente. ')
        if offer.get('preference', {}).get('step', 'slots') != 'slots':
            return fresh_menu('Selecao invalida. Escolha novamente. ')
        slot = session["selected_slot"]
        chosen = next((tuple(x) for x in offer["options"] if x[0] == slot), None)
        if chosen is None:
            return fresh_menu('Selecao invalida. Escolha novamente. ')
        if input_kind != "button_reply" or not _INTERACTIVE_ID.fullmatch(text):
            return "Use Confirmar ou Voltar na selecao atual. Se precisar de ajuda, contate a recepcao por outro canal."
        if hmac.compare_digest(text, _offer_code(offer, slot, "back", digest_key)):
            response = fresh_menu()
        elif hmac.compare_digest(text, _offer_code(offer, slot, "confirm", digest_key)):
            binding = None
            if _calendar is not None:
                binding = _calendar_binding(cur, clinic, digest, offer, slot,
                                            _confirmation_event_digest, _calendar, final=True)
                if _calendar.revalidate_selection(cur,binding,offer) is not True:
                    raise ValueError('Calendar selection revalidation required')
            elif chosen not in SLOTS or chosen not in _slots_available(cur, clinic):
                return fresh_menu('Esse horario mudou ou ficou indisponivel. Escolha novamente. ')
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
            inserted, deadline = _claim_confirmed_booking(cur, clinic=clinic, digest=digest,
                session=session, slot=slot, offer=offer, binding=binding, calendar=_calendar,
                enforce_window=enforce_window, capture_confirmation=capture_confirmation,
                confirmation_event_digest=_confirmation_event_digest)
            if deadline == "offer_expired":
                return fresh_menu('Esta oferta venceu antes da reserva. Escolha novamente. ')
            if deadline not in (None, "open"):
                session.update(stage="slots", selected_slot=None, offer_snapshot=None)
                _save_session(cur, clinic, digest, session)
                return phase_reply(deadline)
            if inserted:
                session["stage"] = "booked"
                response = ("SIMULACAO CONFIRMADA! Sua vaga ficticia foi reservada. "
                            "Nenhuma consulta real foi marcada.")
                if _calendar is not None:
                    _calendar_pending['binding'] = binding
                    _calendar_pending['offer_expires'] = offer['expires']
                    reply_plan.clear()
                    response = ''  # source event remains held until applied+outbox commit
            elif enforce_window and (state := phase(cur,clinic,lock=True)) != "open":
                # The five-minute window elapsed DURING confirmation.
                # Retain no booking and do not mistake this for slot contention.
                return phase_reply(state)
            else:
                session["stage"] = "slots"
                session["selected_slot"] = None
                response = fresh_menu('A vaga nao foi reservada (indisponivel ou prazo encerrado). Escolha novamente. ')
        else:
            return "Esse botao nao pertence a selecao atual. Use os botoes atuais."
    else:
        raise RuntimeError("Unknown fictional phase")
    _save_session(cur,clinic,digest,session)
    return response


@schema_boundary
def ingest_pilot_message(raw: bytes, *, clinic_id: str, digest_key: bytes,
                         test_phone_number_id: str, dsn: str,
                         offer_ttl_seconds=None, capture_confirmation: bool = False,
                         calendar_enabled: bool = False, calendar_provider=None,
                         calendar_adapter=None, cancel_adapter=None, waitlist_adapter=None, waitlist_handoff=None, waitlist_bridge=None) -> dict:
    """Verified signature/route must already have been checked by caller.

    capture_confirmation is opt-in and requires the separately reviewed schema.
    It preserves fictional confirmation provenance ONLY, not Google consent or
    CREATE authority. No legacy backfill, schema application or host gate here.

    calendar_enabled is independently default-off. When enabled, missing trusted
    provider fails closed without fictional slots. provider(clinic,digest) is a
    context manager yielding options(cur)/check(cur,binding), see
    _calendar_options. Its shared occupancy lock must last through COMMIT.
    Adapter only stages on this cursor; candidate/network execution happens
    separately after commit. No scheduler, provider or Google authority is wired
    by this module. Use only an approved test calendar, never clinical production.

    The returning sender is ephemeral, used by a separate opt-in sender
    module only after a DB claim and explicit feature gates.
    """
    if type(capture_confirmation) is not bool:
        raise ValueError("Invalid confirmation capture mode")
    if type(calendar_enabled) is not bool:
        raise ValueError('Invalid Calendar mode')
    if calendar_enabled:
        capture_confirmation = True
        if calendar_provider is not None:
            from .family_calendar_write_pg import FamilyCalendarWritePG
            if not callable(calendar_provider) or type(calendar_adapter) is not FamilyCalendarWritePG:
                raise ValueError('Trusted Calendar provider and journal required')
            calendar_adapter._enabled_check()
    if (not isinstance(clinic_id,str) or not clinic_id or
            not isinstance(digest_key,bytes) or len(digest_key) < 32 or
            not isinstance(dsn,str) or not dsn.startswith(("postgresql://","postgres://"))):
        raise ValueError("Missing pilot configuration")
    if cancel_adapter is not None:
        from .family_cancel_integration_pg import FamilyCancelIntegrationPG
        if (not calendar_enabled or type(cancel_adapter) is not FamilyCancelIntegrationPG
                or cancel_adapter.provider is not calendar_provider):
            raise ValueError('Protected cancellation integration required')
    if waitlist_handoff is not None:
        from .family_waitlist_handoff_pg import FamilyWaitlistHandoffPG
        if (not calendar_enabled or type(waitlist_handoff) is not FamilyWaitlistHandoffPG
                or waitlist_adapter is not waitlist_handoff.waitlist
                or waitlist_handoff.waitlist.provider is not calendar_provider
                or not hmac.compare_digest(waitlist_handoff.key,digest_key)):
            raise ValueError('Protected waitlist handoff required')
    if waitlist_bridge is not None:
        from .family_waitlist_confirmation_bridge import FamilyWaitlistConfirmationBridge
        if (type(waitlist_bridge) is not FamilyWaitlistConfirmationBridge
                or waitlist_bridge.handoff is not waitlist_handoff or waitlist_bridge.enabled is not True):
            raise ValueError('Protected same-host response bridge required')
    event = _parse(raw, phone_id=test_phone_number_id)
    if event['kind']=='message' and event['body'].startswith(('NXW1.','NXW2.')) and waitlist_handoff is None:
        raise PermissionError('Waitlist handoff disabled; no response queued')
    if event['kind']=='message' and event['body'].startswith('NXW2.') and waitlist_bridge is None:
        raise PermissionError('Versioned booking requires admitted confirmation bridge')
    sender_digest = _digest(digest_key, "family_contact", clinic_id, event["sender"])
    event_digest = _digest(digest_key, "family_pilot_event", clinic_id,
                           event["kind"], event["provider_id"],
                           event.get("status", ""))
    from .google_service_scram_pg import connect_service
    from .family_pilot_window import phase, phase_reply

    with ExitStack() as gate_scope, connect_service(dsn, connect_timeout=5,
            options="-c statement_timeout=5000 -c lock_timeout=2000") as conn:
        calendar = (gate_scope.enter_context(_calendar_scope(calendar_provider, clinic_id, sender_digest))
                    if calendar_enabled and calendar_provider is not None and event['kind'] == 'message'
                    and event['body'] != 'PARAR' else None)
        with conn.cursor() as cur:
            if calendar is not None:
                calendar.begin(cur)
            # Schema provisioning is an explicit operator migration, never
            # a webhook side effect. Any missing schema rolls this transaction
            # back and propagates a controlled error (no authorized ACK).
            require_runtime_schema(cur, capture_confirmation=capture_confirmation,
                episodes_enabled=bool(calendar is not None and getattr(calendar,'episodes_enabled',False)))
            from .family_pilot_receipts import record_verified_receipt
            cur.execute("""SELECT role,consent_confirmed FROM nexus_family_pilot_contacts
                WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE""",
                (clinic_id, sender_digest))
            participant = cur.fetchone()
            if participant is None:
                raise NotPilotMessage()
            role, consent = participant
            if event['kind']=='message' and event['body'].startswith(('NXW1.','NXW2.')) and (role not in ('PAI','MAE','IRMA','ESPOSA') or consent is not True):
                raise PermissionError('Current consenting patient required for handoff')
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
            reply_plan = {}
            calendar_pending = {}
            calendar_selected = {}
            cancel_pending = {}
            waitlist_action = None
            waitlist_input = False
            waitlist_confirmation = None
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
                if calendar_enabled and waitlist_adapter is not None and role in ("PAI","MAE","IRMA","ESPOSA"):waitlist_action="PARAR"
            elif calendar_enabled:
                if not consent and event['body'] == 'ACEITO':
                    cur.execute('''UPDATE nexus_family_pilot_contacts SET consent_confirmed=TRUE
                        WHERE clinic_id=%s AND contact_digest=%s''', (clinic_id,sender_digest))
                    consent = True
                if not consent:
                    reply = ''
                    outcome = 'waiting_consent'
                elif (waitlist_adapter is not None and role in ('PAI','MAE','IRMA','ESPOSA')
                        and event.get('input_kind','text')=='text' and event['body'] in ('ENTRAR NA FILA','SAIR DA FILA')):
                    waitlist_action=event['body']
                    # Explicit enrollment acknowledgement, NOT a prepared offer.
                    reply=('Pedido de fila recebido para validacao. Nenhuma vaga reservada ou convite enviado.'
                           if waitlist_action=='ENTRAR NA FILA' else 'Saida da fila registrada. Nenhuma reserva alterada.')
                elif (waitlist_handoff is not None and role in ('PAI','MAE','IRMA','ESPOSA')
                        and event['body'].startswith(('NXW1.','NXW2.'))):
                    # Reserved internal flow: no reply plan, no sender/outbox.
                    # The concrete adapter verifies HMAC and correlated delivery
                    # after this signed input event is persisted below.
                    waitlist_input=True;reply='';outcome='waitlist_interest'
                    if waitlist_bridge is not None:
                        waitlist_confirmation=waitlist_bridge.preview(cur,parsed=event,clinic=clinic_id,
                            contact=sender_digest,event=event_digest)
                        if waitlist_confirmation is not None:
                            reply_plan=waitlist_confirmation;reply=reply_plan['text']
                elif role=='MEDICO' and cancel_adapter is not None:
                    reply=(cancel_adapter.doctor_view(cur,clinic_id,sender_digest)
                        if event['body'] in ('AGENDA','RESUMO','NEXUS MEDICO','ACEITO')
                        else 'Medico de teste: envie AGENDA ou RESUMO (somente leitura).')
                    outcome='doctor_view'
                elif calendar is None or role == 'MEDICO':
                    reply = 'Agenda aprovada indisponivel neste canal. Nenhum agendamento confirmado.'
                    outcome = 'calendar_unavailable'
                else:
                    reply = _patient_turn(cur,clinic_id,sender_digest,
                        'NEXUS PILOTO' if event['body'] == 'ACEITO' else event['body'],
                        enforce_window=True, input_kind=event.get('input_kind','text'),
                        offer_ttl_seconds=offer_ttl_seconds,digest_key=digest_key,
                        reply_plan=reply_plan,capture_confirmation=True,
                        _confirmation_event_digest=event_digest,
                        _calendar=calendar,_calendar_pending=calendar_pending,_calendar_selected=calendar_selected,
                        _cancel=cancel_adapter,_cancel_pending=cancel_pending)
                    outcome = 'calendar_pending' if calendar_pending else 'calendar_prompt'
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
                                                  "NEXUS PILOTO",enforce_window=True,
                                                  offer_ttl_seconds=offer_ttl_seconds,
                                                  digest_key=digest_key, reply_plan=reply_plan)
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
                                      enforce_window=True, input_kind=event.get("input_kind", "text"),
                                      offer_ttl_seconds=offer_ttl_seconds,
                                      digest_key=digest_key, reply_plan=reply_plan,
                                      capture_confirmation=capture_confirmation,
                                      _confirmation_event_digest=event_digest)
                if reply.startswith("O desafio ainda nao abriu"):
                    outcome = "before_open"
                elif reply.startswith("DESAFIO ENCERRADO"):
                    outcome = "after_close"
                elif reply.startswith("SIMULACAO CONFIRMADA"):
                    outcome = "confirmed"
                elif reply.startswith(("Outro participante", "Esse horario", "A vaga nao")):
                    outcome = "slot_conflict"
            if reply_plan and waitlist_confirmation is None:
                from .family_pilot_buttons import validate_slot_payload
                validate_slot_payload(reply_plan)
                if reply_plan["interactive"]["body"]["text"] != reply:
                    raise ValueError("Reply text and payload disagree")
            cur.execute("""INSERT INTO nexus_family_pilot_events
                (clinic_id,event_digest,sender_digest,reply_text,reply_payload,delivery_state)
                VALUES(%s,%s,%s,%s,%s::jsonb,%s)""",
                (clinic_id,event_digest,sender_digest,reply,
                 json.dumps(reply_plan, separators=(",", ":")) if reply_plan else None,
                 "queued" if reply and not calendar_selected else "none"))
            if waitlist_input:
                handoff_result=waitlist_handoff.consume(cur,clinic=clinic_id,contact=sender_digest,event=event_digest,
                    text=event['body'],input_kind=event.get('input_kind','text'))
                from .family_waitlist_handoff_pg import BookingConfirmation
                if type(handoff_result) is BookingConfirmation:
                    if waitlist_confirmation is not None or reply_plan or reply:
                        raise PermissionError('Booking acceptance cannot also queue a prompt')
                    _stage_waitlist_confirmation(cur, confirmation=handoff_result,
                        clinic=clinic_id, digest=sender_digest, event_digest=event_digest,
                        calendar=calendar, pending=calendar_pending)
                    outcome = 'calendar_pending'
                if waitlist_confirmation is not None:
                    if handoff_result!='selected':raise PermissionError('Only selection may prepare a response')
                    waitlist_bridge.record(cur,parsed=event,clinic=clinic_id,contact=sender_digest,
                        event=event_digest,plan=waitlist_confirmation)
            cur.execute("""INSERT INTO nexus_family_pilot_audit
                (clinic_id,event_digest,role,event_kind,outcome)
                VALUES (%s,%s,%s,%s,%s)""",
                (clinic_id,event_digest,role,
                 "status" if event["kind"]=="status" else
                 ("doctor" if role=="MEDICO" else "patient"),outcome))
            if waitlist_action is not None:
                waitlist_adapter.record_action(cur,clinic=clinic_id,contact=sender_digest,
                    event=event_digest,action=waitlist_action)
                if waitlist_action=='ENTRAR NA FILA' and getattr(waitlist_adapter,'_recipients',None) is not None:
                    waitlist_adapter._recipients.enroll(cur,parsed=event,clinic=clinic_id,
                        contact=sender_digest,event=event_digest)
            if calendar_pending:
                # Event FK and journal are in THIS transaction. Any failure rolls
                # back reservation, session, dedup and held event together.
                calendar_adapter.prepare_in_transaction(cur, calendar_pending['binding'], calendar.check)
    result = {"ack_authorized": True, "new": True,
            "sender": event["sender"] if reply else None,
            "event_digest": event_digest, "reply": reply or None,
            "kind": event["kind"], "real_booking": False, "receipt": receipt}
    # Internal-only locator, after the outer transaction has committed. No raw
    # recipient is returned; the HTTP host must never serialize this field.
    if waitlist_confirmation is not None:
        result['_private_waitlist_confirmation']=(clinic_id,event_digest)
    if calendar_pending:
        binding=calendar_pending['binding']
        result['_private_staged']=(binding.intent.clinic_id,binding.contact_digest,
            binding.source_event_digest,binding.intent.operation_id,calendar_pending['offer_expires'],role)
    if cancel_pending:
        result['_private_cancel']=tuple(cancel_pending[k] for k in ('clinic','contact','event','operation','expires','role'))
    if calendar_selected:
        result['_private_selection']=(calendar_selected['clinic'],calendar_selected['contact'],
                                      calendar_selected['offer'],calendar_selected['event'])
    return result

