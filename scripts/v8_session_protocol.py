"""Pure, narrowly scoped WhatsApp protocol for the resumable solo V8 session.

The owner worker persists the planned payload and actions before sending. The
receiver only stores signed raw envelopes; the worker authenticates them again
with ``inspect_incoming``. Neither parsing nor a valid token grants permission
to change session state or book: the owner must also match the current phase,
generation, immutable request, committed ACCEPTED outbox, and unique event.

Rendering is deterministic and does not read a clock, environment, or network.
All action deadlines are part of their HMAC. Sending and applying an action
still require the host's fresh authority and messaging-window checks.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re
import unicodedata
from zoneinfo import ZoneInfo

from nexus_integrado.nexus_adaptacao.integration_envelope import (
    inspect_signed_webhook, _reject_duplicate_json_fields,
)


_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_PHONE = re.compile(r"[1-9][0-9]{9,14}\Z")
_PHONE_ID = re.compile(r"[1-9][0-9]{4,39}\Z")
_PROVIDER = re.compile(r"wamid\.[A-Za-z0-9._:+/=-]{1,490}\Z")
_TOKEN = re.compile(r"NXS8S\.[0-9a-f]{64}\Z")
_UTC = timezone.utc
_BRASILIA = ZoneInfo("America/Sao_Paulo")
_MAX_AGE = timedelta(hours=24)
_FUTURE_SKEW = timedelta(seconds=30)
_PROMPT_SKEW = timedelta(seconds=5)
_TOKEN_FIELDS = (
    "session_id", "clinic_id", "sender_digest", "generation", "message_key",
    "role", "action", "choice", "binding_hash", "request_hash", "expires_at",
)
_ROLE_ACTIONS = {
    "PATIENT": frozenset(("SELECT", "CONFIRM", "CHANGE", "RENEW")),
    "PROFESSIONAL_TEST": frozenset(("APPROVE", "CHANGE")),
}
_KINDS = frozenset(("resume", "offer", "patient_review", "patient_pending",
                    "professional_review", "renew", "confirmed", "status"))
_LABELS = {
    "motive": {"avaliacao_ficticia": "Avaliação", "limpeza_ficticia": "Limpeza",
               "revisao_ficticia": "Revisão"},
    "visit": {"primeira_consulta": "Primeira consulta", "retorno": "Retorno"},
    "exams": {"sim": "Sim", "nao": "Não", "nao_sei": "Não sei"},
    "exam_kind": {"radiografia_ficticia": "Radiografia",
                  "tomografia_ficticia": "Tomografia", "outro_exame_ficticio": "Outro"},
}


def _utc(value):
    if type(value) is str:
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if (type(value) is not datetime or value.tzinfo is None
            or value.utcoffset() is None):
        raise ValueError("Aware UTC time required")
    return value.astimezone(_UTC)


def _iso(value):
    return _utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def _key(value):
    if type(value) is not bytes or not 32 <= len(value) <= 8192:
        raise ValueError("Private digest key required")
    return value


def _ref(value):
    if type(value) is not str or _REF.fullmatch(value) is None:
        raise ValueError("Bound reference required")
    return value


def _digest(value):
    if type(value) is not str or _DIGEST.fullmatch(value) is None:
        raise ValueError("Bound digest required")
    return value


def sender_digest(*, digest_key, clinic_id, sender):
    """Same clinic-scoped sender identity as the existing V6/V7 pilot."""
    _key(digest_key)
    _ref(clinic_id)
    if type(sender) is not str or _PHONE.fullmatch(sender) is None:
        raise ValueError("Private sender required")
    return hmac.new(digest_key, ("sender\0" + clinic_id + "\0" + sender).encode(),
                    hashlib.sha256).hexdigest()


def _action_fields(action):
    if type(action) is not dict or not set(_TOKEN_FIELDS) <= set(action):
        raise ValueError("Persisted session action required")
    fields = {key: action[key] for key in _TOKEN_FIELDS}
    for key in ("session_id", "clinic_id", "message_key"):
        _ref(fields[key])
    for key in ("sender_digest", "binding_hash", "request_hash"):
        _digest(fields[key])
    if (type(fields["generation"]) is not int or fields["generation"] < 0
            or fields["role"] not in _ROLE_ACTIONS
            or fields["action"] not in _ROLE_ACTIONS[fields["role"]]
            or type(fields["choice"]) is not str):
        raise ValueError("Scoped session action required")
    if fields["action"] in ("SELECT", "CONFIRM", "APPROVE"):
        _ref(fields["choice"])
    elif fields["choice"] != "":
        raise ValueError("Unexpected session action choice")
    fields["expires_at"] = _iso(fields["expires_at"])
    return fields


def action_token(action, *, digest_key):
    """An opaque capability for exactly one persisted role/action/request."""
    value = {"domain": "nexus-v8-session-action-v1", **_action_fields(action)}
    return "NXS8S." + hmac.new(_key(digest_key), _json(value), hashlib.sha256).hexdigest()


def _answers(value):
    if (type(value) is not dict or set(value) not in (
            {"motive", "visit", "exams"}, {"motive", "visit", "exams", "exam_kind"})
            or ("exam_kind" in value) != (value.get("exams") == "sim")
            or any(type(answer) is not str or answer not in _LABELS[field]
                   for field, answer in value.items())):
        raise ValueError("Confirmed structured intake required")
    return dict(value)


def _brief(answers):
    exams = _LABELS["exams"][answers["exams"]]
    if "exam_kind" in answers:
        exams += " — " + _LABELS["exam_kind"][answers["exam_kind"]]
    return ("Motivo: " + _LABELS["motive"][answers["motive"]]
            + "\nAtendimento: " + _LABELS["visit"][answers["visit"]]
            + "\nExames: " + exams)


def _base_fields(session):
    """Validate immutable snapshot fields without claiming sender authority."""
    if type(session) is not dict or type(session.get("state")) is not dict:
        raise ValueError("Owner session snapshot required")
    for key in ("session_id", "clinic_id"):
        _ref(session[key])
    _digest(session["sender_digest"])
    _digest(session["binding_hash"])
    if (type(session.get("generation")) is not int or session["generation"] < 0
            or type(session.get("revision")) is not int or session["revision"] < 0
            or type(session.get("phase")) is not str
            or type(session.get("audio_enabled")) is not bool
            or session.get("audio_enabled") is True and (
                type(session.get("audio_protocol_version")) is not int
                or session["audio_protocol_version"] != 2)
            or type(session.get("self_review_approved")) is not bool
            or type(session.get("calendar_id")) is not str
            or not 1 <= len(session["calendar_id"]) <= 1024):
        raise ValueError("Exact text-session binding required")
    opened, expires = _utc(session["confirmed_at"]), _utc(session["expires_at"])
    if not timedelta(0) < expires - opened <= _MAX_AGE:
        raise ValueError("Bounded 24-hour session required")
    base = {"session_id": session["session_id"], "clinic_id": session["clinic_id"],
            "sender_digest": session["sender_digest"],
            "binding_hash": session["binding_hash"], "generation": session["generation"],
            "calendar_id": session["calendar_id"],
            "answers": _answers(session["answers"]), "confirmed_at": _iso(opened),
            "expires_at": _iso(expires)}
    if session["audio_enabled"] is True:
        base.update(audio_protocol_version=2, audio_enabled=True)
    return base


def _base(session, recipient, digest_key):
    base = _base_fields(session)
    if not hmac.compare_digest(base["sender_digest"], sender_digest(
            digest_key=digest_key, clinic_id=base["clinic_id"], sender=recipient)):
        raise ValueError("Exact recipient binding required")
    return base


def _options(state):
    rows = state.get("options")
    if type(rows) is not list or not 1 <= len(rows) <= 3:
        raise ValueError("One to three current slots required")
    result = []
    for row in rows:
        if type(row) is not dict or set(row) != {"slot_id", "start", "end"}:
            raise ValueError("Exact slot snapshot required")
        start, end = _utc(row["start"]), _utc(row["end"])
        if not timedelta(0) < end - start <= timedelta(days=1):
            raise ValueError("Valid slot interval required")
        result.append({"slot_id": _ref(row["slot_id"]), "start": _iso(start), "end": _iso(end)})
    if (len({row["slot_id"] for row in result}) != len(result)
            or len({row["start"] for row in result}) != len(result)
            or result != sorted(result, key=lambda row: row["start"])):
        raise ValueError("Unique chronological slots required")
    return result


def _selected(state, options):
    selected = _ref(state.get("selected_slot"))
    matches = [row for row in options if row["slot_id"] == selected]
    if len(matches) != 1:
        raise ValueError("Exact selected slot required")
    return matches[0]


def _when(slot):
    return _utc(slot["start"]).astimezone(_BRASILIA).strftime("%d/%m/%Y às %H:%M")


def _grouped_slots(options):
    """Render one heading per local date; keep individual slot identities."""
    days = {}
    for row in options:
        local = _utc(row["start"]).astimezone(_BRASILIA)
        days.setdefault(local.strftime("%d/%m/%Y"), []).append(local.strftime("%H:%M"))
    return "\n\n".join(day + "\n" + " | ".join(hours) for day, hours in days.items())


def _text(recipient, body):
    return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": recipient,
            "type": "text", "text": {"preview_url": False, "body": body}}


def _buttons(recipient, body, buttons):
    if (type(body) is not str or not 1 <= len(body) <= 1024
            or not 1 <= len(buttons) <= 3
            or any(not 1 <= len(title) <= 20 for title, _ in buttons)):
        raise ValueError("Bounded session buttons required")
    return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": recipient,
            "type": "interactive", "interactive": {"type": "button", "body": {"text": body},
                "action": {"buttons": [{"type": "reply", "reply": {"id": token, "title": title}}
                                       for title, token in buttons]}}}


def _confirmed_text(session, state, options):
    booking = state.get("booking")
    if (session["phase"] != "BOOKED" or type(booking) is not dict
            or booking.get("status") != "CONFIRMED"
            or type(booking.get("event_id")) is not str
            or not re.fullmatch(r"[A-Za-z0-9_.:@+/-]{1,1024}", booking["event_id"])):
        raise ValueError("Verified booking required before confirmation")
    _ref(booking["run_id"])
    _ref(booking["operation_ref"])
    _utc(booking["verified_at"])
    _digest(state["selection_event_digest"])
    _digest(state["confirmation_event_digest"])
    _digest(state["professional_event_digest"])
    if len({state["selection_event_digest"], state["confirmation_event_digest"],
            state["professional_event_digest"]}) != 3:
        raise ValueError("Distinct patient and professional events required")
    return ("Agendamento confirmado para " + _when(_selected(state, options))
            + " (horário de Brasília).")


def _message_request(session, kind, base):
    """One canonical business context for image/text plans and audio identity."""
    if kind not in _KINDS:
        raise ValueError()
    state, phase = session["state"], session["phase"]
    slot_unavailable_notice = (state.get("reason") == "SLOT_NO_LONGER_AVAILABLE"
        and type(state.get("reason_message_version")) is int
        and state["reason_message_version"] == 1)
    deadline = _utc(base["expires_at"])
    context = {"session": base, "kind": kind}
    if kind == "status":
        # Only an explicit, authenticated request creates a status reply.
        # Inbox/status bookkeeping revisions never change action identity.
        context["status_event_digest"] = _digest(state["status_event_digest"])
    specs = []
    role = "PATIENT"
    body = ""
    if kind == "resume":
        body = ("Vamos continuar de onde você parou. Suas respostas confirmadas foram "
                "preservadas. Vou consultar novos horários. A consulta só será confirmada "
                "após o aceite do profissional.")
    elif kind in ("offer", "patient_review", "professional_review"):
        required = {"offer": "OFFERED", "patient_review": "SELECTED",
                    "professional_review": "AWAITING_PROFESSIONAL"}[kind]
        if phase != required:
            raise ValueError()
        options = _options(state)
        if kind == "offer":
            deadline = _utc(state["offer_expires_at"])
            if deadline >= min(_utc(row["start"]) for row in options):
                raise ValueError()
            context["options"] = options
            body = ("Horários disponíveis (horário de Brasília):\n\n"
                    + "\n".join(_when(row) for row in options)
                    + "\n\nEscolha uma opção para revisar.")
            if state.get("offer_layout_version") == 2:
                context["offer_layout_version"] = 2
                body = ("Horários disponíveis (horário de Brasília):\n\n"
                        + _grouped_slots(options) + "\n\nEscolha uma opção para revisar.")
            specs = [("SELECT", row["slot_id"], _utc(row["start"]).astimezone(
                _BRASILIA).strftime("%d/%m %H:%M")) for row in options]
        else:
            slot = _selected(state, options)
            context["selected_slot"] = slot
            context["selection_event_digest"] = _digest(state["selection_event_digest"])
            if kind == "patient_review":
                deadline = _utc(state["offer_expires_at"])
                body = ("Você escolheu " + _when(slot) + " (horário de Brasília).\n\n"
                        + _brief(base["answers"])
                        + "\n\nConfirma esta escolha para a etapa de aprovação profissional?")
                specs = [("CONFIRM", slot["slot_id"], "Confirmar"),
                         ("CHANGE", "", "Outros horários")]
            else:
                if session["self_review_approved"] is not True:
                    raise ValueError()
                role = "PROFESSIONAL_TEST"
                deadline = _utc(state["professional_expires_at"])
                if deadline > _utc(slot["start"]) - timedelta(minutes=5):
                    raise ValueError()
                confirmation = _digest(state["confirmation_event_digest"])
                if confirmation == context["selection_event_digest"]:
                    raise ValueError()
                context["confirmation_event_digest"] = confirmation
                context["self_review_approved"] = True
                body = ("Profissional — teste\n\nHorário: " + _when(slot)
                        + " (horário de Brasília).\n" + _brief(base["answers"])
                        + "\n\nNeste teste, aprova este horário?")
                specs = [("APPROVE", slot["slot_id"], "Aprovar"),
                         ("CHANGE", "", "Outro horário")]
            if deadline >= _utc(slot["start"]):
                raise ValueError()
    elif kind == "patient_pending":
        if phase != "AWAITING_PROFESSIONAL":
            raise ValueError()
        body = ("Sua escolha foi recebida e aguarda a aprovação do profissional. "
                "A consulta ainda não está confirmada.")
    elif kind == "renew":
        if phase != "NEEDS_REOFFER":
            raise ValueError()
        if state.get('reason') in ('PATIENT_CANCELLED_REQUEST','PATIENT_CHANGED_REQUEST'):
            context['native_request_event_digest'] = _digest(state['native_request_event_digest'])
            context['reason'] = state['reason']
            body = ('A escolha anterior foi interrompida. Suas respostas foram preservadas. '
                    'Se quiser iniciar outra escolha, toque em Ver novos horários.')
        elif slot_unavailable_notice:
            context["reason"] = state["reason"]
            context["reason_message_version"] = 1
            body = ("O horário escolhido não está mais disponível. Suas respostas foram "
                    "preservadas. Quer consultar novos horários?")
        else:
            body = ("O prazo desta escolha terminou. Suas respostas foram preservadas. "
                    "Quer consultar novos horários?")
        specs = [("RENEW", "", "Ver novos horários")]
    elif kind == 'status' and state.get('status_reply_kind') in (
            'CLARIFY', 'CANCEL_UNAVAILABLE', 'CHANGE_UNAVAILABLE'):
        # These are informational, not receipts or authority to mutate.
        reply_kind = state['status_reply_kind']
        context['status_reply_kind'] = reply_kind
        body = {
            'CLARIFY': ('Olá! Sou a NIA. Como posso ajudar? Você quer marcar uma nova consulta, '
                        'remarcar, cancelar ou consultar um horário? Nenhuma alteração foi realizada.'),
            'CANCEL_UNAVAILABLE': ('Entendi que você quer cancelar uma consulta. Não consegui '
                        'iniciar o cancelamento com segurança. Nenhuma consulta foi cancelada. '
                        'Por favor, procure a clínica para verificar.'),
            'CHANGE_UNAVAILABLE': ('Entendi que você quer remarcar uma consulta. Não consegui '
                        'iniciar a alteração com segurança. O horário não foi alterado. '
                        'Por favor, procure a clínica para verificar.'),
        }[reply_kind]
    elif kind == 'status' and phase == 'BOOKED' and state.get('native_booking_notice') is not None:
        notice = state['native_booking_notice']
        fields = {'version','origin_sha256','booking_revision','state','starts_at','ends_at','state_sha256'}
        if (type(notice) is not dict or set(notice) != fields
                or type(notice['version']) is not int or notice['version'] != 1
                or type(notice['booking_revision']) is not int or notice['booking_revision'] < 0
                or notice['state'] not in ('ACTIVE','CANCELLED','PENDING_CHANGE')):
            raise ValueError('Verified current booking notice required')
        _digest(notice['origin_sha256']); _digest(notice['state_sha256'])
        start, end = _utc(notice['starts_at']), _utc(notice['ends_at'])
        if end-start != timedelta(minutes=30):
            raise ValueError('Current booking interval required')
        if notice['state'] == 'CANCELLED':
            if notice['booking_revision'] == 0:
                raise ValueError('Cancellation result required')
            body = 'Agendamento cancelado.'
        elif notice['state'] == 'PENDING_CHANGE':
            body = 'Seu pedido de alteração está em verificação. Aguarde a confirmação antes de considerar a mudança concluída.'
        else:
            body = ('Agendamento confirmado para ' + start.astimezone(_BRASILIA).strftime('%d/%m/%Y às %H:%M')
                    + ' (horário de Brasília).')
        context['native_booking_notice'] = dict(notice)
    elif kind == "confirmed" or (kind == "status" and phase == "BOOKED"):
        body = _confirmed_text(session, state, _options(state))
        context["booking"] = {key: state["booking"][key] for key in (
            "status", "run_id", "operation_ref", "event_id", "verified_at")}
        if (kind == "status" and state.get("reason") in (
                "BOOKING_REQUIRES_REVIEW", "CALENDAR_EPOCH_REQUIRES_REVIEW")):
            # Preserve the verified reservation evidence without treating
            # an unfinished operational check as a completed interaction.
            body = ("Seu pedido está salvo. Há uma verificação pendente "
                    "antes de concluir o atendimento.")
            context["reason"] = state["reason"]
    elif kind == "status":
        bodies = {
            "NEEDS_OFFER": "Suas respostas foram preservadas. Vou consultar horários disponíveis.",
            "NEEDS_REOFFER": "O prazo desta escolha terminou. Envie continuar para consultar novos horários.",
            "OFFERED": "Os horários enviados aguardam sua escolha. Use uma opção da mensagem mais recente.",
            "SELECTED": "Sua escolha aguarda confirmação. Use Confirmar ou Outros horários na mensagem mais recente.",
            "AWAITING_PROFESSIONAL": "Sua escolha aguarda a aprovação do profissional.",
            "APPROVED": "A aprovação foi recebida. Estou verificando a disponibilidade para concluir a reserva.",
            "BOOKING": "A reserva está sendo verificada. Aguarde a confirmação do agendamento.",
            "EXPIRED": "Esta sessão terminou. Suas respostas foram preservadas para uma nova solicitação.",
            "CLOSED": "Esta sessão terminou. Suas respostas foram preservadas para uma nova solicitação.",
            "HOLD": "A solicitação precisa de uma verificação antes de continuar.",
        }
        if phase not in bodies:
            raise ValueError()
        body = bodies[phase]
        context["phase"] = phase
        if phase == 'NEEDS_REOFFER' and state.get('reason') in ('PATIENT_CANCELLED_REQUEST','PATIENT_CHANGED_REQUEST'):
            context['native_request_event_digest'] = _digest(state['native_request_event_digest'])
            context['reason'] = state['reason']
            body = 'A escolha anterior foi interrompida. Envie continuar se quiser consultar novos horários.'
        if phase == "NEEDS_REOFFER" and slot_unavailable_notice:
            context["reason"] = state["reason"]
            context["reason_message_version"] = 1
            body = ("O horário escolhido não está mais disponível. "
                    "Envie continuar para consultar novos horários.")
        if phase == "NEEDS_OFFER" and state.get("initial_query_only") is True:
            context["initial_query_only"] = True
            body = ("Suas respostas estão salvas. Envie continuar para consultar "
                    "horários disponíveis.")
        access = state.get("access_status")
        if phase in ("NEEDS_OFFER", "APPROVED") and access in (
                "ACCESS_RENEWAL_REQUIRED", "ACCESS_UNAVAILABLE", "TOKEN_WAIT",
                "WAIT_FOR_TOKEN_EXPIRY") and not (
                phase == "NEEDS_OFFER" and state.get("initial_query_only") is True):
            context["access_status"] = access
            if access in ("TOKEN_WAIT", "WAIT_FOR_TOKEN_EXPIRY"):
                body = "Seu pedido está salvo. Aguarde um pouco para continuarmos."
            else:
                body = ("Seu pedido está salvo. O acesso à agenda precisa ser "
                        "restabelecido para continuar.")
    if (not _utc(base["confirmed_at"]) < deadline <= _utc(base["expires_at"])
            or any(ord(char) < 32 and char != "\n" for char in body)):
        raise ValueError()
    if kind in ("resume", "offer", "patient_review"):
        body = "Paciente — teste\n\n" + body
    expires_at = _iso(deadline)
    context["expires_at"] = expires_at
    context["role"] = role
    request_hash = hashlib.sha256(_json(context)).hexdigest()
    message_key = f"{kind}:{base['generation']}:{request_hash[:16]}"
    return dict(context=context, request_hash=request_hash, message_key=message_key,
        expires_at=expires_at, role=role, specs=specs, body=body, phase=phase)


def session_message_identity(session, kind):
    """Pure semantic identity only; never sender, media, or SEND authority.

    Delivery callbacks and real-user window bookkeeping may change a revision
    while the approved message remains identical. Audio shares that exact
    identity, so a callback cannot create a second provider send.
    """
    try:
        request = _message_request(session, kind, _base_fields(session))
        return {key: request[key] for key in ('message_key', 'request_hash', 'expires_at')}
    except Exception:
        raise PermissionError("V8 session message identity unavailable") from None


def build_message(session, kind, digest_key, recipient, *, presentation=None):
    """Return JSON-safe ``payload/actions/message_key/expires_at`` to persist.

    Dates come from the immutable owner snapshot; no wall-clock check occurs
    here. The worker must validate the current session, appointment deadline,
    and latest actual user-message window immediately before attempting SEND.
    """
    try:
        if kind not in _KINDS:
            raise ValueError()
        base = _base(session, recipient, digest_key)
        request = _message_request(session, kind, base)
        phase, body, specs, role = (request[key] for key in ('phase', 'body', 'specs', 'role'))
        expires_at, request_hash, message_key = (request[key]
            for key in ('expires_at', 'request_hash', 'message_key'))
        actions, buttons = [], []
        for name, choice, title in specs:
            action = {key: base[key] for key in (
                "session_id", "clinic_id", "sender_digest", "generation", "binding_hash")}
            action.update(message_key=message_key, role=role, action=name, choice=choice,
                          request_hash=request_hash, expires_at=expires_at)
            action["token"] = action_token(action, digest_key=digest_key)
            actions.append(action)
            buttons.append((title, action["token"]))
        payload = _buttons(recipient, body, buttons) if buttons else _text(recipient, body)
        if len(_json(payload)) > 8192:
            raise ValueError()
        notification_only = (not actions and (kind == "confirmed"
            or kind == "status" and phase in ("EXPIRED", "HOLD", "BOOKED")))
        # A text-only status/receipt may explain an expired session within a
        # separately proved real user-message window. The semantic hash remains
        # pinned to the ORIGINAL intake deadline; no action gains more time.
        plan = {"payload": payload, "actions": actions, "message_key": message_key,
                "expires_at": None if notification_only else expires_at}
        if presentation is not None:
            from .v8_session_image import validate_presentation
            from .v8_session_presentation import seal_presentation
            descriptor = validate_presentation(presentation)
            if descriptor != presentation:
                raise ValueError()
            if payload['type'] == 'text':
                caption = payload['text']['body']
                if not 1 <= len(caption) <= 1024:
                    raise ValueError()
                payload = {key: value for key, value in payload.items() if key not in ('type', 'text')}
                payload.update(type='image', image={'id': descriptor['media_id'], 'caption': caption})
            elif payload['type'] == 'interactive' and payload['interactive']['type'] == 'button':
                payload['interactive']['header'] = {'type': 'image', 'image': {'id': descriptor['media_id']}}
            else:
                raise ValueError()
            if len(_json(payload)) > 8192:
                raise ValueError()
            plan.update(payload=payload, presentation=descriptor)
            plan['presentation_hmac'] = seal_presentation(session['session_id'], plan, digest_key=digest_key)
        return plan
    except Exception:
        raise PermissionError("V8 session message unavailable") from None


def validate_session_payload(payload, *, session, kind, digest_key, recipient, presentation=None):
    """Reject all edits, extra fields, recipients, and foreign token namespaces."""
    expected = build_message(session, kind, digest_key, recipient, presentation=presentation)["payload"]
    if type(payload) is not dict or payload != expected:
        raise PermissionError("Exact V8 session payload required")
    return expected


def inspect_incoming(raw, signature, *, app_secret, digest_key, clinic_id,
                     phone_id, sender, now):
    """Authenticate one exact pilot event; return data only, never an approval.

    ACTION still needs the persisted plan, ``verify_action``, current-session
    reconstruction, and atomic owner transition. Unknown/legacy tokens and
    ordinary text are IGNORED so the owner can record and ACK them durably.
    Only oi/continuar/horarios request RENEW, never CONFIRM or APPROVE.
    QUERY is a separate read-only user question, not permission to continue.
    STATUS is harmless delivery data and cannot authorize a session action.
    """
    try:
        now = _utc(now)
        identity = sender_digest(digest_key=digest_key, clinic_id=clinic_id, sender=sender)
        if type(phone_id) is not str or _PHONE_ID.fullmatch(phone_id) is None:
            raise ValueError()
        route = inspect_signed_webhook(raw, signature, app_secret=app_secret,
                                       clinic_phone_ids={clinic_id: phone_id})
        if route["clinic_id"] != clinic_id or route["item_count"] != 1:
            raise ValueError()
        envelope = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
        entries = envelope["entry"]
        if len(entries) != 1 or len(entries[0]["changes"]) != 1:
            raise ValueError()
        value = entries[0]["changes"][0]["value"]
        messages, statuses = value.get("messages", []), value.get("statuses", [])
        if bool(messages) == bool(statuses):
            raise ValueError()
        status = bool(statuses)
        event = (statuses if status else messages)[0]
        if (type(event) is not dict
                or event.get("recipient_id" if status else "from") != sender
                or type(event.get("id")) is not str or _PROVIDER.fullmatch(event["id"]) is None
                or type(event.get("timestamp")) is not str
                or re.fullmatch(r"[0-9]{1,12}", event["timestamp"]) is None):
            raise ValueError()
        timestamp = datetime.fromtimestamp(int(event["timestamp"]), _UTC)
        if timestamp > now + _FUTURE_SKEW:
            raise ValueError()
        identifier = event["id"]
        label = "event"
        if status:
            if event.get("status") not in ("sent", "delivered", "read", "failed"):
                raise ValueError()
            label = "v8-session-status"
            identifier += "\0" + event["status"] + "\0" + event["timestamp"]
        elif now - timestamp >= _MAX_AGE:
            raise ValueError()
        event_digest = hmac.new(digest_key,
            (label + "\0" + clinic_id + "\0" + identifier).encode(), hashlib.sha256).hexdigest()
        result = {"kind": "STATUS" if status else "IGNORED", "event_digest": event_digest,
                  "sender_digest": identity, "timestamp": timestamp,
                  "provider_event_id": event["id"], "token": None, "context_id": None}
        if status:
            result["status"] = event["status"]
            return result
        context = event.get("context")
        if context is not None:
            if (type(context) is not dict or type(context.get("id")) is not str
                    or _PROVIDER.fullmatch(context["id"]) is None):
                raise ValueError()
            result["context_id"] = context["id"]
        if event.get("type") == "text":
            if "interactive" in event or type(event.get("text")) is not dict:
                raise ValueError()
            body = event["text"].get("body")
            if type(body) is not str or len(body) > 4096:
                raise ValueError()
            word = unicodedata.normalize("NFC", body).strip().casefold()
            plain = "".join(ch for ch in unicodedata.normalize("NFKD", word)
                            if not unicodedata.combining(ch))
            plain = " ".join(re.findall(r"[a-z0-9]+", plain))
            if plain in ("oi", "ola", "oie", "bom dia", "boa tarde", "boa noite", "continuar",
                         "horarios", "ver horarios"):
                result["kind"] = "RENEW"
            elif plain in ("status", "situacao", "meu horario", "meus horarios"):
                result["kind"] = "QUERY"
            elif body.strip():
                # A fallback asks for clarification, never an unrelated receipt.
                result["kind"] = "CLARIFY"
        elif event.get("type") == "interactive":
            if "text" in event or type(event.get("interactive")) is not dict:
                raise ValueError()
            interaction = event["interactive"]
            reply_type = interaction.get("type")
            if reply_type not in ("button_reply", "list_reply"):
                return result
            other = "list_reply" if reply_type == "button_reply" else "button_reply"
            if other in interaction or type(interaction.get(reply_type)) is not dict:
                raise ValueError()
            token = interaction[reply_type].get("id")
            if type(token) is str and _TOKEN.fullmatch(token) is not None:
                result.update(kind="ACTION", token=token)
        return result
    except Exception:
        raise PermissionError("V8 session event unavailable") from None


def verify_action(event, action, *, digest_key, now, prompt_id, prompt_sent_at,
                  self_review_approved=False):
    """Verify a persisted action against one authenticated event and receipt.

    The host supplies provider_id and attempted_at from an ACCEPTED outbox.
    It must independently compare this plan to a reconstruction of the CURRENT
    session before applying it; old but authentic plans do not renew authority.
    """
    try:
        fields = _action_fields(action)
        now, sent = _utc(now), _utc(prompt_sent_at)
        if (type(event) is not dict or event.get("kind") != "ACTION"
                or type(event.get("token")) is not str or _TOKEN.fullmatch(event["token"]) is None
                or type(action.get("token")) is not str or _TOKEN.fullmatch(action["token"]) is None
                or type(prompt_id) is not str or _PROVIDER.fullmatch(prompt_id) is None
                or (event.get("context_id") is not None and event["context_id"] != prompt_id)
                or event.get("sender_digest") != fields["sender_digest"]
                or (fields["role"] == "PROFESSIONAL_TEST" and self_review_approved is not True)):
            raise ValueError()
        _digest(event["event_digest"])
        if (type(event.get("provider_event_id")) is not str
                or _PROVIDER.fullmatch(event["provider_event_id"]) is None):
            raise ValueError()
        timestamp, expires = _utc(event["timestamp"]), _utc(fields["expires_at"])
        if (not sent <= now < expires or timestamp < sent - _PROMPT_SKEW
                or timestamp > now + _FUTURE_SKEW or timestamp >= expires
                or now - timestamp >= _MAX_AGE):
            raise ValueError()
        expected = action_token(fields, digest_key=digest_key)
        if (not hmac.compare_digest(action["token"], expected)
                or not hmac.compare_digest(event["token"], expected)):
            raise ValueError()
        return {**fields, "event_digest": event["event_digest"], "timestamp": timestamp,
                "provider_event_id": event["provider_event_id"], "context_id": event.get("context_id")}
    except Exception:
        raise PermissionError("V8 session action unavailable") from None
