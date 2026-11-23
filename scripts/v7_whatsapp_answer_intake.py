"""Authenticated V7 questionnaire replies; no ACK, persistence or send authority.

Host supplies the current prompt ID from a committed provider receipt, persists
the event digest and transition atomically, and checks run/STOP authority again.
Unquoted numeric text is deliberately not assigned to a possibly newer prompt.
"""
from dataclasses import dataclass
import hashlib
import hmac
import json
import re
from nexus_integrado.nexus_adaptacao.integration_envelope import (
    inspect_signed_webhook, _reject_duplicate_json_fields,
)

_ID = re.compile(r"wamid\.[A-Za-z0-9._:+/=-]{1,490}\Z")


def question_token(*, digest_key, conversation_ref, clinic_id, sender, revision, choice):
    if (type(digest_key) is not bytes or len(digest_key) < 32
            or any(type(v) is not str or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', v)
                   for v in (conversation_ref, clinic_id, sender))
            or type(revision) is not int or revision < 0 or choice not in ('1','2','3')):
        raise ValueError('Trusted question binding required')
    value = '\0'.join(('v7-question', conversation_ref, clinic_id, sender, str(revision), choice))
    return 'NXS7.'+hmac.new(digest_key, value.encode(), hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class VerifiedAnswer:
    event_digest: str
    sender_digest: str
    revision: int
    choice: str


def inspect_answer(raw, signature, *, app_secret, digest_key, clinic_id,
                   phone_id, sender, prompt_id, revision, choices,
                   prompt_sent_at, now, max_age=900, enabled=False,
                   conversation_ref=None):
    """Accept only an exact quoted current-question choice within its window.

    Returned values are data, never permission to book or acknowledge Meta.
    Replays still require a durable unique event digest in the host inbox.
    """
    try:
        if (enabled is not True or type(digest_key) is not bytes
                or len(digest_key) < 32 or type(revision) is not int or revision < 0
                or type(sender) is not str or not re.fullmatch(r"[0-9]{10,15}", sender)
                or type(prompt_id) is not str or not _ID.fullmatch(prompt_id)
                or type(choices) is not tuple or not choices
                or len(set(choices)) != len(choices)
                or any(type(x) is not str or x not in ("1", "2", "3") for x in choices)
                or any(type(x) is not int for x in (prompt_sent_at, now, max_age))
                or max_age is not None and (type(max_age) is not int or not 0 < max_age <= 900)
                or not 0 <= prompt_sent_at <= now
                or max_age is not None and now - prompt_sent_at > max_age):
            raise ValueError()
        route = inspect_signed_webhook(raw, signature, app_secret=app_secret,
                                       clinic_phone_ids={clinic_id: phone_id})
        if route["clinic_id"] != clinic_id or route["item_count"] != 1:
            raise ValueError()
        body = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
        entries = body["entry"]
        if len(entries) != 1 or len(entries[0]["changes"]) != 1:
            raise ValueError()
        value = entries[0]["changes"][0]["value"]
        if value.get("statuses") or len(value.get("messages", [])) != 1:
            raise ValueError()
        event = value["messages"][0]
        if (event.get("from") != sender
                or not _ID.fullmatch(event.get("id", ""))):
            raise ValueError()
        timestamp = event.get("timestamp")
        if type(timestamp) is not str or not re.fullmatch(r"[0-9]{1,12}", timestamp):
            raise ValueError()
        if not prompt_sent_at <= int(timestamp) <= now:
            raise ValueError()
        if event.get('type') == 'text':
            if event.get('context', {}).get('id') != prompt_id:
                raise ValueError()
            choice = event['text']['body']
            if type(choice) is not str or choice.strip() not in choices:
                raise ValueError()
            choice = choice.strip()
        elif event.get('type') == 'interactive':
            interaction = event['interactive']
            if (type(interaction) is not dict or interaction.get('type') != 'button_reply'
                    or 'list_reply' in interaction
                    or event.get('context', {}).get('id', prompt_id) != prompt_id):
                raise ValueError()
            token = interaction['button_reply']['id']
            if type(token) is not str or not re.fullmatch(r'NXS7\.[0-9a-f]{64}', token):
                raise ValueError()
            matches = [c for c in choices if hmac.compare_digest(token, question_token(
                digest_key=digest_key, conversation_ref=conversation_ref, clinic_id=clinic_id,
                sender=sender, revision=revision, choice=c))]
            if len(matches) != 1:
                raise ValueError()
            choice = matches[0]
        else:
            raise ValueError()
        def digest(label, identifier):
            return hmac.new(digest_key,
                (label + "\0" + clinic_id + "\0" + identifier).encode(),
                hashlib.sha256).hexdigest()
        return VerifiedAnswer(digest("event", event["id"]),
                              digest("sender", sender), revision, choice)
    except Exception:
        raise PermissionError("V7 questionnaire answer unavailable") from None

