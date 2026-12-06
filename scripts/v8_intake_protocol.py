"""Pure, versioned intake for the existing isolated solo test.

The owner must authenticate raw Meta bytes with ``inspect_incoming``, verify an
action against its committed ACCEPTED receipt, and atomically deduplicate the
event with the state transition. This module never sends, persists, books, or
grants Calendar authority. A COMPLETE intake only confirms its questionnaire.

Rendering and historical presentation checks deliberately do not read a clock
or contact a provider. Fresh image authority and the actual messaging window
remain mandatory immediately before SEND.
"""
import base64
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import hmac
import json
import os
import re
import unicodedata

from .v8_contextual_text import classify_text, response_prefix, validate_context
from .v6_intake_sequence import QUESTIONS
from .v7_conversation import QUESTION_LABELS, REVIEW_LABELS, review_text
from .v8_session_image import validate_presentation
from .v8_session_presentation import resolve_presentation, seal_presentation
from .v8_session_protocol import (
    _digest, _iso, _json, _key, _ref, _utc, sender_digest,
    inspect_incoming as _inspect_session_incoming,
)


_PATIENT = "5511995814886"
_PHONE = "1368227223044885"


def _multi():
    return os.environ.get("NEXUS_V8_MULTI_PATIENT") == "YES"


def _number(value):
    return type(value) is str and re.fullmatch(r"[1-9][0-9]{9,14}", value) is not None
_PROVIDER = re.compile(r"wamid\.[A-Za-z0-9._:+/=-]{1,490}\Z")
_TOKEN = re.compile(r"NXS8I\.[0-9a-f]{64}\Z")
_MAX_AGE = timedelta(hours=24)
_FUTURE_SKEW = timedelta(seconds=30)
_PROMPT_SKEW = timedelta(seconds=5)
_FIELDS = ("intake_id", "clinic_id", "sender_digest", "binding_hash", "revision",
           "stage", "message_key", "message_digest", "choice", "expires_at")
_QUESTIONS = {name.upper(): name for name in QUESTIONS}
_REVIEWS = {"REVIEW_" + stage: field for stage, field in _QUESTIONS.items()}
_V1_STAGES = frozenset({"WAIT_USER", "FINAL_REVIEW", "COMPLETE", *_QUESTIONS, *_REVIEWS})
STAGES = _V1_STAGES | {"MODE"}
_START_WORDS = frozenset(("oi", "olá", "ola", "bom dia", "boa tarde", "boa noite",
                          "continuar", "agendar"))
_COMPOUND_START = re.compile(
    r"(?:oi|ol[áa]|bom dia|boa tarde|boa noite)[\s,.!]+"
    r"(?:quero|gostaria de|preciso)\s+(?:agendar|marcar)"
    r"(?:\s+(?:uma )?consulta)?[.!]?"
)


def initial_state(protocol_version=1):
    """Keep the historical six-field state exact unless V2 is explicit."""
    if type(protocol_version) is not int or protocol_version not in (1, 2):
        raise ValueError("Supported intake protocol version required")
    state = dict(stage="WAIT_USER", answers={}, pending_choice=None, last_user_at=None,
                 completion_event_digest=None, confirmed_at=None)
    if protocol_version == 2:
        state.update(protocol_version=2, mode=None)
    return state


def protocol_version(state):
    """Read the immutable state discriminator without accepting bool/int aliases."""
    if type(state) is not dict:
        raise PermissionError("V8 intake version unavailable")
    if "protocol_version" not in state:
        return 1
    if type(state["protocol_version"]) is not int or state["protocol_version"] != 2:
        raise PermissionError("V8 intake version unavailable")
    return 2


def audio_enabled(state):
    """Only an explicit, validated V2 audio choice enables voice interpretation."""
    value = validate_state(state)
    return protocol_version(value) == 2 and value["mode"] == "audio"


def _utc_string(value):
    if type(value) is not str:
        raise ValueError()
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() != timedelta(0):
        raise ValueError()
    return _utc(parsed)


def _same(left, right):
    """JSON equality without Python's bool/int or tuple/list equivalence."""
    if type(left) is not type(right):
        return False
    if type(right) is dict:
        return set(left) == set(right) and all(_same(left[k], right[k]) for k in right)
    if type(right) is list:
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right))
    return left == right


def allows_text_context(state):
    return (state["stage"] not in ("WAIT_USER", "MODE", "COMPLETE")
            and (protocol_version(state) == 1 or state["mode"] == "text"))


def validate_state(state):
    """Validate the exact confirmed-answer prefix and return a canonical copy."""
    try:
        version = protocol_version(state)
        stages = _V1_STAGES if version == 1 else STAGES
        if (type(state) is not dict or set(state) not in (set(initial_state(version)), set(initial_state(version)) | {"conversation"})
                or type(state["stage"]) is not str or state["stage"] not in stages
                or type(state["answers"]) is not dict):
            raise ValueError()
        stage, answers, pending = state["stage"], state["answers"], state["pending_choice"]
        if version == 2:
            if stage in ("WAIT_USER", "MODE"):
                if state["mode"] is not None:
                    raise ValueError()
            elif type(state["mode"]) is not str or state["mode"] not in ("text", "audio"):
                raise ValueError()
        if "conversation" in state:
            if stage in ("WAIT_USER", "MODE") or (version == 2 and state["mode"] != "text"):
                raise ValueError()
            validate_context(state["conversation"])
        if any(field not in QUESTIONS or type(value) is not str
               or value not in QUESTIONS[field][1] for field, value in answers.items()):
            raise ValueError()
        prefixes = {
            "WAIT_USER": set(), "MODE": set(), "MOTIVE": set(), "REVIEW_MOTIVE": set(),
            "VISIT": {"motive"}, "REVIEW_VISIT": {"motive"},
            "EXAMS": {"motive", "visit"}, "REVIEW_EXAMS": {"motive", "visit"},
            "EXAM_KIND": {"motive", "visit", "exams"},
            "REVIEW_EXAM_KIND": {"motive", "visit", "exams"},
        }
        if stage in prefixes:
            if set(answers) != prefixes[stage]:
                raise ValueError()
            if stage in ("EXAM_KIND", "REVIEW_EXAM_KIND") and answers["exams"] != "sim":
                raise ValueError()
        elif (set(answers) != {"motive", "visit", "exams"} | (
                {"exam_kind"} if answers.get("exams") == "sim" else set())):
            raise ValueError()
        if stage in _REVIEWS:
            if type(pending) is not str or pending not in tuple(
                    str(i + 1) for i in range(len(QUESTIONS[_REVIEWS[stage]][1]))):
                raise ValueError()
        elif pending is not None:
            raise ValueError()
        value = deepcopy(state)
        if stage == "WAIT_USER":
            if state["last_user_at"] is not None:
                raise ValueError()
        else:
            value["last_user_at"] = _iso(_utc_string(state["last_user_at"]))
        if stage == "COMPLETE":
            _digest(state["completion_event_digest"])
            value["confirmed_at"] = _iso(_utc_string(state["confirmed_at"]))
            if value["confirmed_at"] != value["last_user_at"]:
                raise ValueError()
        elif state["completion_event_digest"] is not None or state["confirmed_at"] is not None:
            raise ValueError()
        return value
    except Exception:
        raise PermissionError("V8 intake state unavailable") from None


def _snapshot(snapshot, *, digest_key=None, recipient=None):
    if type(snapshot) is not dict:
        raise ValueError()
    for name in ("intake_id", "clinic_id"):
        _ref(snapshot[name])
    for name in ("sender_digest", "binding_hash"):
        _digest(snapshot[name])
    patient = snapshot.get("patient_sender") if _multi() else _PATIENT
    if _multi():
        identity_ok = (_number(patient) and _number(snapshot.get("professional_sender"))
                       and type(snapshot.get("phone_id")) is str
                       and re.fullmatch(r"[0-9]{8,20}", snapshot["phone_id"]) is not None)
    else:
        identity_ok = (snapshot.get("patient_sender") == _PATIENT
                       and snapshot.get("professional_sender") == _PATIENT
                       and snapshot.get("phone_id") == _PHONE)
    if (not identity_ok
            or snapshot.get("self_review_approved") is not True
            or type(snapshot.get("revision")) is not int or not 0 <= snapshot["revision"] <= 10**9
            or type(snapshot.get("calendar_id")) is not str
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{2,249}", snapshot["calendar_id"]) is None
            or snapshot["calendar_id"].casefold() in ("primary", "default", "personal", "principal")):
        raise ValueError()
    if recipient is not None and (type(recipient) is not str or recipient != patient):
        raise ValueError()
    if digest_key is not None:
        _key(digest_key)
        if not hmac.compare_digest(snapshot["sender_digest"], sender_digest(
                digest_key=digest_key, clinic_id=snapshot["clinic_id"], sender=patient)):
            raise ValueError()
    created, expires = _utc_string(snapshot["created_at"]), _utc_string(snapshot["expires_at"])
    if not timedelta(0) < expires - created <= _MAX_AGE:
        raise ValueError()
    state = validate_state(snapshot["state"])
    version = snapshot.get("protocol_version", 1)
    if type(version) is not int or version != protocol_version(state):
        raise ValueError()
    if state["last_user_at"] is not None and not created <= _utc(state["last_user_at"]) < expires:
        raise ValueError()
    base = {name: snapshot[name] for name in ("intake_id", "clinic_id", "calendar_id",
            "sender_digest", "patient_sender", "professional_sender", "phone_id",
            "binding_hash", "self_review_approved", "revision")}
    base.update(created_at=_iso(created), expires_at=_iso(expires), state=state)
    if version == 2:
        base["protocol_version"] = 2
    return base


def _choices(stage):
    if stage == "MODE":
        return [("AUDIO", "Por áudio"), ("TEXT", "Por texto")]
    if stage in _QUESTIONS:
        field = _QUESTIONS[stage]
        return [(str(i + 1), label) for i, label in enumerate(QUESTION_LABELS[field])]
    if stage in _REVIEWS or stage == "FINAL_REVIEW":
        return list(zip(("CONFIRM", "CORRECT"), REVIEW_LABELS))
    return []


def action_token(action, *, digest_key):
    """Bind one current intake prompt; never a booking-session capability."""
    if type(action) is not dict or set(action) not in (set(_FIELDS), {*_FIELDS, "token"}):
        raise ValueError("Exact intake action required")
    value = {name: action[name] for name in _FIELDS}
    for name in ("intake_id", "clinic_id", "message_key"):
        _ref(value[name])
    for name in ("sender_digest", "binding_hash", "message_digest"):
        _digest(value[name])
    if (type(value["revision"]) is not int or not 0 <= value["revision"] <= 10**9
            or type(value["stage"]) is not str or value["stage"] not in STAGES
            or type(value["choice"]) is not str
            or value["choice"] not in {choice for choice, _ in _choices(value["stage"])}):
        raise ValueError("Scoped intake choice required")
    value["expires_at"] = _iso(_utc(value["expires_at"]))
    value["domain"] = "nexus-v8-fresh-intake-action-v1"
    return "NXS8I." + hmac.new(_key(digest_key), _json(value), hashlib.sha256).hexdigest()


def _summary(answers):
    def label(field):
        return QUESTION_LABELS[field][QUESTIONS[field][1].index(answers[field])]
    body = "Motivo: " + label("motive") + "\nAtendimento: " + label("visit") + "\nExames: " + label("exams")
    if "exam_kind" in answers:
        body += " — " + label("exam_kind")
    return body


def build_message(snapshot, *, digest_key, recipient, presentation=None):
    """Render the current prompt; WAIT_USER cannot initiate an outbound send."""
    try:
        base = _snapshot(snapshot, digest_key=digest_key, recipient=recipient)
        state, stage = base["state"], base["state"]["stage"]
        if stage == "WAIT_USER":
            raise ValueError()
        specs = _choices(stage)
        if stage == "MODE":
            body = ("Olá! Eu sou a NIA, assistente virtual da Clínica fictícia Lucas. 🦷"
                    "\n\nEste é um atendimento odontológico de teste com informações fictícias."
                    "\n\nVocê prefere ser atendido por áudio ou por texto?")
        elif stage in _QUESTIONS:
            body = QUESTIONS[_QUESTIONS[stage]][0]
            if stage == "MOTIVE" and protocol_version(state) == 1:
                body = ("Olá! Eu sou a NIA. Este novo teste será por texto, com informações "
                        "fictícias. Vamos responder uma pergunta por vez.\n\n" + body)
        elif stage in _REVIEWS:
            body = review_text("review_" + _REVIEWS[stage], state["pending_choice"])
        elif stage == "FINAL_REVIEW":
            summary = _summary(state["answers"])
            if protocol_version(state) == 2:
                summary = "Formato: " + ("Áudio" if audio_enabled(state) else "Texto") + "\n" + summary
            body = ("Confira as respostas deste novo teste:\n\n" + summary
                    + "\n\nConfirma este resumo para consultar horários? A consulta só será "
                      "confirmada depois da escolha do horário e da aprovação do profissional.")
        else:
            body = ("Respostas confirmadas. A consulta ainda depende da escolha do horário "
                    "e da aprovação do profissional.")
        if state.get("conversation") and state["conversation"]["reply"] is not None:
            body = response_prefix(state["conversation"]) + "\n\n" + body
        if (not 1 <= len(body) <= 1024 or any(ord(c) < 32 and c != "\n" for c in body)
                or len(specs) > 3 or any(not 1 <= len(title) <= 20 for _, title in specs)):
            raise ValueError()
        # The canonical semantic message excludes its own capabilities, avoiding
        # circular hashes. Presentation independently seals the complete payload.
        message_digest = hashlib.sha256(_json(dict(domain="nexus-v8-fresh-intake-message-v1",
            intake=base, recipient=recipient, body=body,
            buttons=[dict(choice=choice, title=title) for choice, title in specs]))).hexdigest()
        message_key = f"intake:{base['revision']}:{stage.lower()}:{message_digest[:16]}"
        actions = []
        for choice, _ in specs:
            action = {name: base[name] for name in ("intake_id", "clinic_id", "sender_digest",
                       "binding_hash", "revision", "expires_at")}
            action.update(stage=stage, message_key=message_key,
                          message_digest=message_digest, choice=choice)
            action["token"] = action_token(action, digest_key=digest_key)
            actions.append(action)
        payload = dict(messaging_product="whatsapp", recipient_type="individual", to=recipient)
        if actions:
            payload.update(type="interactive", interactive=dict(type="button", body=dict(text=body),
                action=dict(buttons=[dict(type="reply", reply=dict(id=action["token"], title=title))
                    for action, (_, title) in zip(actions, specs)])))
        else:
            payload.update(type="text", text=dict(preview_url=False, body=body))
        plan = dict(message_key=message_key, payload=payload, actions=actions, expires_at=base["expires_at"])
        if presentation is not None:
            descriptor = validate_presentation(presentation)
            if not _same(descriptor, presentation):
                raise ValueError()
            if actions:
                payload["interactive"]["header"] = dict(type="image", image=dict(id=descriptor["media_id"]))
            else:
                del payload["text"]
                payload.update(type="image", image=dict(id=descriptor["media_id"], caption=body))
            plan["presentation"] = descriptor
            plan["presentation_hmac"] = seal_presentation(base["intake_id"], plan, digest_key=digest_key)
        if len(_json(payload)) > 8192:
            raise ValueError()
        return plan
    except Exception:
        raise PermissionError("V8 intake message unavailable") from None


def validate_payload(payload, *, snapshot, digest_key, recipient, presentation=None):
    expected = build_message(snapshot, digest_key=digest_key, recipient=recipient,
                             presentation=presentation)["payload"]
    if not _same(payload, expected):
        raise PermissionError("Exact V8 intake payload required")
    return expected


def inspect_incoming(raw, signature, *, app_secret, digest_key, clinic_id, phone_id, sender, now,
                     protocol_version=1, compound_start=True):
    """Use the established exact-byte Meta authentication before classifying."""
    try:
        if ((not (_number(sender) and type(phone_id) is str and re.fullmatch(r"[0-9]{8,20}", phone_id))
                    if _multi() else (sender != _PATIENT or phone_id != _PHONE))
                or type(protocol_version) is not int or protocol_version not in (1, 2)):
            raise ValueError()
        result = _inspect_session_incoming(raw, signature, app_secret=app_secret, digest_key=digest_key,
            clinic_id=clinic_id, phone_id=phone_id, sender=sender, now=now)
        if result["kind"] == "STATUS":
            return result
        # The established parser already rejects duplicate JSON and ambiguous
        # envelopes. Re-reading these authenticated bytes grants no new trust.
        item = json.loads(raw)["entry"][0]["changes"][0]["value"]["messages"][0]
        result.update(kind="QUERY" if result["kind"] == "QUERY" else "IGNORED", token=None)
        if item.get("type") == "text":
            word = unicodedata.normalize("NFC", item["text"]["body"]).strip().casefold()
            if word in _START_WORDS or (compound_start and _COMPOUND_START.fullmatch(word)):
                result["kind"] = "START"
        elif item.get("type") == "interactive":
            interaction = item["interactive"]
            if interaction.get("type") in ("button_reply", "list_reply"):
                token = interaction[interaction["type"]].get("id")
                if type(token) is str and _TOKEN.fullmatch(token):
                    result.update(kind="ACTION", token=token)
        elif item.get("type") == "audio" and protocol_version == 2:
            if "text" in item or "interactive" in item or type(item.get("audio")) is not dict:
                raise ValueError()
            audio = item["audio"]
            media = dict(media_id=audio.get("id"), media_sha256=audio.get("sha256"),
                         mime_type=audio.get("mime_type"))
            _voice_metadata(media)
            result.update(kind="VOICE", **media)
        return result
    except Exception:
        raise PermissionError("V8 intake event unavailable") from None


def _event(event, base, now):
    now = _utc(now)
    if (type(event) is not dict or event.get("kind") not in ("START", "ACTION", "QUERY", "IGNORED", "STATUS", "VOICE")
            or event.get("sender_digest") != base["sender_digest"]
            or type(event.get("provider_event_id")) is not str
            or not _PROVIDER.fullmatch(event["provider_event_id"])):
        raise ValueError()
    if event["kind"] == "VOICE":
        if protocol_version(base["state"]) != 2 or event.get("token") is not None:
            raise ValueError()
        _voice_metadata(event)
    _digest(event["event_digest"])
    stamp = _utc(event["timestamp"])
    created, expires = _utc(base["created_at"]), _utc(base["expires_at"])
    if (not created <= now < expires or not created <= stamp < expires
            or stamp > now + _FUTURE_SKEW or now - stamp >= _MAX_AGE
            or (base["state"]["last_user_at"] is not None
                and stamp < _utc(base["state"]["last_user_at"]))):
        raise ValueError()
    return stamp


def _voice_metadata(value):
    """Validate authenticated media descriptors; never fetch or transcribe them."""
    media_id, digest, mime = (value.get("media_id"), value.get("media_sha256"), value.get("mime_type"))
    if (type(media_id) is not str or not re.fullmatch(r"[0-9]{5,40}", media_id)
            or type(digest) is not str or type(mime) is not str
            or mime.split(";", 1)[0].strip().lower() != "audio/ogg"):
        raise ValueError()
    if re.fullmatch(r"[A-Fa-f0-9]{64}", digest) is None:
        raw = base64.b64decode(digest, validate=True)
        if len(raw) != 32 or base64.b64encode(raw).decode("ascii") != digest:
            raise ValueError()
    return dict(media_id=media_id, media_sha256=digest, mime_type=mime)


def verify_voice_reply(event, receipt, snapshot, *, digest_key, now, delivered_at=None):
    """Bind a real voice note to one current, immutable accepted prompt.

    The caller authenticates the raw note and, when needed, the delivery
    callback. ``delivered_at`` is the provider timestamp from that callback,
    never merely HTTP acceptance or a local observation time. An unquoted
    note requires this evidence. Provider times have second precision.

    The returned descriptor grants no interpretation or persistence authority.
    The owner must journal the transcript/choice attestation and recheck this
    binding during replay before calling ``transition_voice``.
    """
    try:
        base = _snapshot(snapshot, digest_key=digest_key, recipient=snapshot["patient_sender"])
        stamp = _event(event, base, now)
        if (not audio_enabled(base["state"])
                or base["state"]["stage"] not in {*_QUESTIONS, *_REVIEWS, "FINAL_REVIEW"}
                or event["kind"] != "VOICE" or type(receipt) is not dict
                or receipt.get("state") != "ACCEPTED"
                or type(receipt.get("provider_id")) is not str
                or not _PROVIDER.fullmatch(receipt["provider_id"])
                or event["provider_event_id"] == receipt["provider_id"]):
            raise ValueError()
        presentation = resolve_presentation(receipt, session_id=base["intake_id"], digest_key=digest_key)
        expected = build_message(snapshot, digest_key=digest_key, recipient=base["patient_sender"],
                                 presentation=presentation)
        if (_utc(receipt.get("expires_at")) != _utc(expected["expires_at"])
                or any(not _same(receipt.get(name), value) for name, value in expected.items()
                       if name != "expires_at")):
            raise ValueError()
        sent, at = _utc(receipt["attempted_at"]), _utc(now)
        if (not _utc(base["created_at"]) <= sent <= at < _utc(expected["expires_at"])
                or stamp < sent.replace(microsecond=0)
                or (base["state"]["last_user_at"] is not None
                    and sent < _utc(base["state"]["last_user_at"]))):
            raise ValueError()
        context = event.get("context_id")
        if context is not None and context != receipt["provider_id"]:
            raise ValueError()
        if context is None or delivered_at is not None:
            delivered = _utc(delivered_at)
            if not sent.replace(microsecond=0) <= delivered <= stamp <= at + _FUTURE_SKEW:
                raise ValueError()
            if delivered > at:
                raise ValueError()
        descriptor = _voice_metadata(event)
        descriptor.update(prompt_key=expected["message_key"], prompt_id=receipt["provider_id"],
            revision=base["revision"], stage=base["state"]["stage"], event_digest=event["event_digest"])
        return descriptor
    except Exception:
        raise PermissionError("V8 intake voice reply unavailable") from None


def verify_reply(event, receipt, snapshot, *, digest_key, now):
    """Return the choice only for the exact current accepted prompt and reply.

    Image validity is historical here: the committed descriptor and complete
    message seal must match, but a later media expiry never erases evidence.
    Current intake/action deadlines and actual reply freshness still apply.
    """
    try:
        base = _snapshot(snapshot, digest_key=digest_key, recipient=snapshot["patient_sender"])
        stamp = _event(event, base, now)
        if (type(receipt) is not dict or receipt.get("state") != "ACCEPTED"
                or event["kind"] != "ACTION" or type(event.get("token")) is not str
                or not _TOKEN.fullmatch(event["token"])
                or type(receipt.get("provider_id")) is not str
                or not _PROVIDER.fullmatch(receipt["provider_id"])
                or event.get("context_id") != receipt["provider_id"]
                or event["provider_event_id"] == receipt["provider_id"]):
            raise ValueError()
        presentation = resolve_presentation(receipt, session_id=base["intake_id"], digest_key=digest_key)
        expected = build_message(snapshot, digest_key=digest_key, recipient=base["patient_sender"],
                                 presentation=presentation)
        # PostgreSQL timestamptz round-trips may expose a datetime or +00:00
        # string. Normalize only this typed column; signed JSON stays exact.
        if (_utc(receipt.get("expires_at")) != _utc(expected["expires_at"])
                or any(not _same(receipt.get(name), value) for name, value in expected.items()
                       if name != "expires_at")):
            raise ValueError()
        sent = _utc(receipt["attempted_at"])
        if (not _utc(base["created_at"]) <= sent <= _utc(now) < _utc(expected["expires_at"])
                or stamp < sent - _PROMPT_SKEW
                or (base["state"]["last_user_at"] is not None
                    and sent < _utc(base["state"]["last_user_at"]))):
            raise ValueError()
        matches = [action for action in expected["actions"]
                   if hmac.compare_digest(action["token"], event["token"])]
        if len(matches) != 1:
            raise ValueError()
        return matches[0]["choice"]
    except Exception:
        raise PermissionError("V8 intake reply unavailable") from None


def transition(snapshot, event, *, choice=None, now):
    """Apply an authenticated event and, for ACTION, a verified current choice.

    The owner must call ``verify_reply`` before supplying ``choice`` and commit
    the inbox digest uniquely with the resulting state. Plain text, audio,
    status receipts, and repeated greetings cannot confirm an answer.
    """
    try:
        base = _snapshot(snapshot)
        state, stage = base["state"], base["state"]["stage"]
        if stage == "COMPLETE":
            return state
        stamp = _event(event, base, now)
        if event["kind"] != "ACTION":
            if choice is not None:
                raise ValueError()
            if stage == "WAIT_USER" and event["kind"] == "START" and event.get("token") is None:
                state.update(stage="MODE" if protocol_version(state) == 2 else "MOTIVE",
                             last_user_at=_iso(stamp))
            return validate_state(state)
        if (type(choice) is not str or choice not in {c for c, _ in _choices(stage)}
                or type(event.get("token")) is not str or not _TOKEN.fullmatch(event["token"])
                or type(event.get("context_id")) is not str or not _PROVIDER.fullmatch(event["context_id"])):
            raise ValueError()
        return _apply_choice(state, event, choice, stamp)
    except Exception:
        raise PermissionError("V8 intake transition unavailable") from None


def transition_context(snapshot, event, text, *, now, negation_v2=True):
    """Signed free text may update context, never an answer or booking authority."""
    base = _snapshot(snapshot)
    state = base["state"]
    stamp = _event(event, base, now)
    if (not allows_text_context(state)
            or event["kind"] not in ("IGNORED", "QUERY", "START")
            or event.get("token") is not None):
        raise PermissionError("Contextual text unavailable")
    state["conversation"] = classify_text(text, previous=state.get("conversation"),
                                          event_digest=event["event_digest"], negation_v2=negation_v2)
    state["last_user_at"] = _iso(stamp)
    return validate_state(state)


def _apply_choice(state, event, choice, stamp):
    stage = state["stage"]
    state["last_user_at"] = _iso(stamp)
    if "conversation" in state:
        state["conversation"]["reply"] = None
    if stage == "MODE":
        state.update(stage="MOTIVE", mode={"TEXT": "text", "AUDIO": "audio"}[choice])
    elif stage in _QUESTIONS:
        state.update(stage="REVIEW_" + stage, pending_choice=choice)
    elif stage in _REVIEWS:
        field = _REVIEWS[stage]
        if choice == "CORRECT":
            state.update(stage=field.upper(), pending_choice=None)
        else:
            value = QUESTIONS[field][1][int(state["pending_choice"]) - 1]
            state["answers"][field] = value
            next_stage = {"motive": "VISIT", "visit": "EXAMS",
                "exams": "EXAM_KIND" if value == "sim" else "FINAL_REVIEW",
                "exam_kind": "FINAL_REVIEW"}[field]
            state.update(stage=next_stage, pending_choice=None)
    elif stage == "FINAL_REVIEW":
        if choice == "CORRECT":
            state.update(stage="MOTIVE", answers={}, pending_choice=None)
        else:
            state.update(stage="COMPLETE", completion_event_digest=event["event_digest"],
                         confirmed_at=_iso(stamp))
    return validate_state(state)


def transition_voice(snapshot, event, *, choice, now):
    """Apply an owner-verified transcript using the original VOICE event.

    The caller must first verify the signed note, exact prompt/receipt and its
    durable transcript attestation. This reducer does not authenticate choices
    on its own, create an ACTION token, choose a mode, or authorize a booking.
    Questions still become pending answers and require a separate review.
    """
    try:
        base = _snapshot(snapshot)
        state, stage = base["state"], base["state"]["stage"]
        stamp = _event(event, base, now)
        if (not audio_enabled(state) or event["kind"] != "VOICE"
                or stage not in {*_QUESTIONS, *_REVIEWS, "FINAL_REVIEW"}
                or type(choice) is not str or choice not in {c for c, _ in _choices(stage)}):
            raise ValueError()
        return _apply_choice(state, event, choice, stamp)
    except Exception:
        raise PermissionError("V8 intake voice transition unavailable") from None
