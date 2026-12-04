"""Minimal Meta Cloud API V6-only transport, exact interactive buttons.

A trusted PRIVATE host injects Meta credentials after independent entitlement
and consent review. This code never reads env, creates tokens, performs any
request on construction, uploads media, or retries an unknown HTTP result.
A separate V6 PostgreSQL outbox must commit ATTEMPTED BEFORE send_once().
"""
from dataclasses import dataclass, field
import json
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from nexus_integrado.nexus_adaptacao.operator_whatsapp_send import (
    TEST_PHONE_ID as LEGACY_TEST_PHONE_ID, _NoRedirect, _pairs, _PROVIDER,
)
from .v6_meta_outbound_payload import build_v6_meta_button_payload, build_v8_meta_slot_list
from .v6_exclusive_meta_line import V6ExclusiveMetaLine, PHONE as TRANSFERRED_TEST_PHONE

_VERSION = re.compile(r"v[0-9]{1,2}\.[0-9]{1,2}\Z")


def booking_receipt_payload(start, *, recipient):
    """Only the confirmed slot time; no provider IDs or debug prefixes."""
    if (type(start) is not datetime or start.tzinfo is None
            or start.utcoffset() is None or type(recipient) is not str
            or re.fullmatch(r"[1-9][0-9]{9,14}", recipient) is None):
        raise PermissionError("Confirmed slot required")
    local = start.astimezone(ZoneInfo("America/Sao_Paulo"))
    body = local.strftime("Agendamento confirmado para %d/%m/%Y às %H:%M")
    return {"messaging_product": "whatsapp", "recipient_type": "individual",
            "to": recipient, "type": "text",
            "text": {"preview_url": False,
                     "body": body + " (horário de Brasília)."}}


@dataclass(frozen=True, repr=False)
class V6MetaSendResult:
    state: str
    provider_id: str | None = field(default=None, repr=False)

    def __repr__(self):
        return "V6MetaSendResult(<redacted>, state=" + self.state + ")"


class V6MetaTestTransport:
    def __init__(self, *, access_token, graph_version, test_phone_number_id,
                 allowed_recipient, opener=None, enabled=False,
                 exclusive_line_authority=None, session_image_authority=None,
                 session_audio_authority=None, clock=None):
        if (type(enabled) is not bool
                or type(access_token) is not str or not 32 <= len(access_token) <= 8192
                or any(ord(c) < 33 or ord(c) > 126 for c in access_token)
                or type(graph_version) is not str
                or _VERSION.fullmatch(graph_version) is None
                or type(test_phone_number_id) is not str
                or re.fullmatch(r"[1-9][0-9]{4,39}",
                                test_phone_number_id) is None
                # Reusing the legacy V5 line would route replies to the old
                # webhook and could disturb its ongoing custody.
                or (test_phone_number_id == LEGACY_TEST_PHONE_ID and (
                    test_phone_number_id != TRANSFERRED_TEST_PHONE
                    or type(exclusive_line_authority) is not V6ExclusiveMetaLine
                    or exclusive_line_authority._token != access_token
                    or exclusive_line_authority._version != graph_version
                    or exclusive_line_authority._enabled is not True))
                or type(allowed_recipient) is not str
                or not re.fullmatch(r"[1-9][0-9]{9,14}", allowed_recipient)
                or opener is not None and not callable(opener)
                or clock is not None and not callable(clock)):
            raise PermissionError("Private Meta test transport unavailable")
        if session_image_authority is not None:
            from .v8_session_image import SessionImageAuthority
            if (type(session_image_authority) is not SessionImageAuthority
                    or not session_image_authority.permits_binding(
                        access_token=access_token, graph_version=graph_version,
                        phone_id=test_phone_number_id)):
                raise PermissionError("Private session image authority unavailable")
        if session_audio_authority is not None:
            from .v8_intake_audio import IntakeAudioAuthority
            if (type(session_audio_authority) is not IntakeAudioAuthority
                    or not session_audio_authority.permits_binding(
                        access_token=access_token, graph_version=graph_version,
                        phone_id=test_phone_number_id)):
                raise PermissionError("Private session audio authority unavailable")
        self._token = access_token
        self._version = graph_version
        self._phone = test_phone_number_id
        self._recipient = allowed_recipient
        self._opener = opener
        self._enabled = enabled
        self._line_authority = exclusive_line_authority
        self._session_image_authority = session_image_authority
        self._session_audio_authority = session_audio_authority
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def __repr__(self):
        return "V6MetaTestTransport(<private test-line grant>)"

    def send_once(self, payload):
        if self._enabled is not True:
            return V6MetaSendResult("UNKNOWN")
        try:
            if (type(payload) is not dict
                    or payload.get("to") != self._recipient
                    or payload.get("type") != "interactive"
                    or type(payload.get("interactive")) is not dict
                    or payload["interactive"].get("type") != "button"):
                return V6MetaSendResult("UNKNOWN")
            # Re-run the strict button payload validation; reject unapproved
            # client-side edits, navigation, recipients or media attachments.
            choices = payload["interactive"].get("action", {}).get("buttons")
            if type(choices) is not list:
                return V6MetaSendResult("UNKNOWN")
            template = {
                "kind": "button",
                "body": payload["interactive"].get("body", {}).get("text"),
                "buttons": [
                    {"id": c["reply"]["id"], "title": c["reply"]["title"]}
                    for c in choices if type(c) is dict
                    and c.get("type") == "reply"
                    and type(c.get("reply")) is dict
                ],
                "choice_ids": [
                    c["reply"]["id"] for c in choices
                    if type(c) is dict and c.get("type") == "reply"
                    and type(c.get("reply")) is dict
                ],
                "does_not_confirm": True,
                "send_performed": False,
                "booking_performed": False,
            }
            if (len(template["buttons"]) != len(choices)
                    or build_v6_meta_button_payload(
                        template, recipient=self._recipient,
                        allowed_recipient=self._recipient) != payload):
                return V6MetaSendResult("UNKNOWN")
            return self._post_once(payload)
        except Exception:
            return V6MetaSendResult("UNKNOWN")

    def send_recovery_notice_once(self, reason, *, not_after, before_post):
        """Exact non-actionable text to the already authenticated recipient.
        Caller must commit its recovery notice attempt before this call.
        """
        bodies = {
            'CAPACITY': 'Recebemos sua mensagem. Estamos com alta demanda e ela está na fila de espera. Se não receber atendimento em até uma hora, envie uma nova mensagem.',
            'EXPIRED': 'Recebemos sua mensagem, mas o tempo seguro para iniciar o atendimento expirou. Envie uma nova mensagem para continuar.',
            'DENIED': 'Não foi possível processar sua mensagem. Envie uma nova mensagem para iniciar o atendimento.',
            'ROUTING_FAILED': 'Recebemos sua mensagem, mas não conseguimos concluir o atendimento. Sua solicitação está registrada para revisão.',
            'ROUTING_UNKNOWN': 'Recebemos sua mensagem. Estamos verificando o atendimento para evitar informações duplicadas. Aguarde a confirmação.',
        }
        if (self._enabled is not True or reason not in bodies or not callable(before_post)
                or type(not_after) is not datetime or not_after.tzinfo is None
                or self._clock() >= not_after):
            return V6MetaSendResult('REJECTED')
        payload = {'messaging_product':'whatsapp','recipient_type':'individual',
                   'to':self._recipient,'type':'text',
                   'text':{'preview_url':False,'body':bodies[reason]}}
        return self._post_once(payload,not_after=not_after,before_post=before_post)

    def send_receipt_once(self, payload):
        """Trusted private caller must commit the RECEIPT claim first."""
        try:
            if self._enabled is not True or type(payload) is not dict:
                return V6MetaSendResult("UNKNOWN")
            body = payload.get("text", {}).get("body", "")
            match = re.fullmatch(
                r"Agendamento confirmado para (\d{2}/\d{2}/\d{4} às \d{2}:\d{2})"
                r" \(horário de Brasília\)\.", body)
            if match is None:
                return V6MetaSendResult("UNKNOWN")
            start = datetime.strptime(match[1], "%d/%m/%Y às %H:%M").replace(
                tzinfo=ZoneInfo("America/Sao_Paulo"))
            if payload != booking_receipt_payload(start, recipient=self._recipient):
                return V6MetaSendResult("UNKNOWN")
            return self._post_once(payload)
        except Exception:
            return V6MetaSendResult("UNKNOWN")

    def send_slot_list_once(self, payload):
        """Use the same one-attempt transport for a validated V8 offer list."""
        try:
            if self._enabled is not True or type(payload) is not dict:
                return V6MetaSendResult('UNKNOWN')
            interactive = payload['interactive']
            action = interactive['action']
            draft = {'kind': 'list', 'body': interactive['body']['text'],
                     'button': action['button'], 'sections': action['sections'],
                     'choice_ids': [row['id'] for section in action['sections'] for row in section['rows']],
                     'does_not_confirm': True, 'send_performed': False, 'booking_performed': False}
            if build_v8_meta_slot_list(draft, recipient=payload['to'],
                                       allowed_recipient=self._recipient) != payload:
                return V6MetaSendResult('UNKNOWN')
            return self._post_once(payload)
        except Exception:
            return V6MetaSendResult('UNKNOWN')

    def send_session_once(self, payload, *, session, kind, digest_key, presentation=None):
        """Send only the exact canonical solo-session payload, once.

        The owner must already have committed ATTEMPTED for this immutable
        snapshot and rechecked current session authority and the actual user
        messaging window. Reconstruction does not extend either permission.
        Legacy V6 send methods and their token namespace remain unchanged.
        """
        try:
            if self._enabled is not True:
                return V6MetaSendResult('UNKNOWN')
            from .v8_session_protocol import validate_session_payload
            validated = validate_session_payload(
                payload, session=session, kind=kind, digest_key=digest_key,
                recipient=self._recipient, presentation=presentation)
            if presentation is not None:
                from .v8_session_image import SessionImageAuthority
                authority = self._session_image_authority
                if (type(authority) is not SessionImageAuthority
                        or not authority.permits_binding(access_token=self._token,
                            graph_version=self._version, phone_id=self._phone)):
                    return V6MetaSendResult('REJECTED')
            return self._post_once(validated, presentation=presentation)
        except Exception:
            return V6MetaSendResult('UNKNOWN')

    def send_intake_once(self, payload, *, snapshot, digest_key, presentation):
        """One canonical, image-bearing reply in the new isolated intake.

        The owner has already committed the exact ATTEMPTED receipt. The
        questionnaire namespace cannot grant a booking or reuse a V8 role
        action. Fresh line and image checks remain inside the same POST path.
        """
        try:
            from .v8_intake_protocol import validate_payload
            from .v8_session_image import SessionImageAuthority
            authority = self._session_image_authority
            if (self._enabled is not True or presentation is None
                    or type(authority) is not SessionImageAuthority
                    or not authority.permits_binding(access_token=self._token,
                        graph_version=self._version, phone_id=self._phone)
                    or snapshot.get('phone_id') != self._phone):
                return V6MetaSendResult('REJECTED')
            validated = validate_payload(payload, snapshot=snapshot,
                digest_key=digest_key, recipient=self._recipient, presentation=presentation)
            return self._post_once(validated, presentation=presentation)
        except Exception:
            return V6MetaSendResult('UNKNOWN')

    def send_audio_once(self, payload, *, snapshot, descriptor, scope, purpose,
                        stage, context_sha256, event_digest=None):
        """Post one approved, claimed audio; never synthesize or upload here."""
        try:
            from .v8_intake_audio import IntakeAudioAuthority, validate_descriptor_for_snapshot
            from .v8_media_contract import audio_deadline, audio_payload, media_context
            from .v8_session_store import _time
            authority = self._session_audio_authority
            if (self._enabled is not True or type(authority) is not IntakeAudioAuthority
                    or not authority.permits_binding(access_token=self._token,
                        graph_version=self._version, phone_id=self._phone)
                    or snapshot.get('phone_id') != self._phone
                    or snapshot.get('patient_sender') != self._recipient):
                return V6MetaSendResult('REJECTED')
            if (media_context(snapshot, scope=scope, purpose=purpose, stage=stage,
                              event_digest=event_digest) != context_sha256
                    or audio_payload(snapshot, descriptor) != payload):
                return V6MetaSendResult('REJECTED')
            if scope == 'INTAKE' and validate_descriptor_for_snapshot(
                    descriptor, snapshot, purpose=purpose) != descriptor:
                return V6MetaSendResult('REJECTED')
            if scope == 'SESSION' and descriptor.get('stage') != stage:
                return V6MetaSendResult('REJECTED')
            now = self._clock()
            last = snapshot['state'].get('last_user_at')
            if (last is None or now < _time(last) or now >= _time(last) + timedelta(hours=24)
                    or now >= _time(snapshot['expires_at'])):
                return V6MetaSendResult('REJECTED')
            not_after = _time(audio_deadline(snapshot, descriptor, scope=scope, stage=stage))
            if now >= not_after:
                return V6MetaSendResult('REJECTED')
            return self._post_once(payload, audio_descriptor=descriptor, not_after=not_after)
        except (PermissionError, ValueError, KeyError, TypeError):
            return V6MetaSendResult('REJECTED')
        except Exception:
            return V6MetaSendResult('UNKNOWN')

    def _native_image_send(self, message, *, validator, not_after, before_post):
        """One already-claimed native notification, with fresh final admission."""
        try:
            from .v8_session_image import SessionImageAuthority
            authority = self._session_image_authority
            if (self._enabled is not True or not callable(before_post)
                    or type(not_after) is not datetime or not_after.tzinfo is None
                    or not_after.utcoffset() is None or self._clock() >= not_after
                    or type(authority) is not SessionImageAuthority
                    or not authority.permits_binding(access_token=self._token,
                        graph_version=self._version, phone_id=self._phone)):
                return V6MetaSendResult('REJECTED')
            payload = validator(message)
            return self._post_once(payload, presentation=message.presentation,
                                   not_after=not_after, before_post=before_post)
        except (PermissionError, ValueError, KeyError, TypeError):
            return V6MetaSendResult('REJECTED')
        except Exception:
            return V6MetaSendResult('UNKNOWN')

    def send_briefing_once(self, message, *, not_after, before_post):
        from .v8_session_briefing import validate_briefing_message
        return self._native_image_send(message,
            validator=lambda value: validate_briefing_message(value,
                recipient=self._recipient, phone_id=self._phone),
            not_after=not_after, before_post=before_post)

    def send_change_once(self, message, *, digest_key, not_after, before_post):
        from .v8_booking_change_protocol import validate_change_message
        return self._native_image_send(message,
            validator=lambda value: validate_change_message(value,
                recipient=self._recipient, phone_id=self._phone, digest_key=digest_key),
            not_after=not_after, before_post=before_post)

    def _post_once(self, payload, *, presentation=None, audio_descriptor=None, not_after=None,
                   before_post=None):
        try:
            # The legacy line remains forbidden unless its transfer is proved
            # with fresh Meta reads before EACH POST, using the same V6 token.
            # Any uncertainty consumes the outbox attempt without a SEND.
            if self._phone == LEGACY_TEST_PHONE_ID and (
                    type(self._line_authority) is not V6ExclusiveMetaLine
                    or not self._line_authority.verify(
                        access_token=self._token, graph_version=self._version,
                        phone_number_id=self._phone)):
                return V6MetaSendResult('REJECTED')
            # Check media after the line's network reads: a descriptor can
            # expire while those reads run. No provider I/O remains between
            # this fresh image check and the one message POST.
            if (presentation is not None
                    and self._session_image_authority.verify(presentation) is not True):
                return V6MetaSendResult('REJECTED')
            if (audio_descriptor is not None
                    and self._session_audio_authority.verify(audio_descriptor) is not True):
                return V6MetaSendResult('REJECTED')
            if not_after is not None and self._clock() >= not_after:
                return V6MetaSendResult('REJECTED')
            data = json.dumps(
                payload, sort_keys=True, separators=(",", ":"),
                ensure_ascii=True).encode("ascii")
            if len(data) > 8192:
                return V6MetaSendResult("UNKNOWN")
            url = ("https://graph.facebook.com/" + self._version + "/" +
                   self._phone + "/messages")
            request = urllib.request.Request(
                url, data=data, method="POST", headers={
                    "Authorization": "Bearer " + self._token,
                    "Content-Type": "application/json",
                    "Accept": "application/json"})
            opener = self._opener
            if opener is None:
                opener = urllib.request.build_opener(_NoRedirect()).open
            # Native callers recheck their committed operation after every
            # line/media read, then bound the actual POST by the same deadline.
            if before_post is not None and (not callable(before_post) or before_post() is not True):
                return V6MetaSendResult('REJECTED')
            if not_after is not None and self._clock() >= not_after:
                return V6MetaSendResult('REJECTED')
            with opener(request, timeout=10) as response:
                raw = response.read(8193)
                if response.status != 200 or len(raw) > 8192:
                    return V6MetaSendResult("UNKNOWN")
                body = json.loads(raw, object_pairs_hook=_pairs)
                messages = body.get("messages") if type(body) is dict else None
                if (type(messages) is not list or len(messages) != 1
                        or type(messages[0]) is not dict
                        or type(messages[0].get("id")) is not str
                        or _PROVIDER.fullmatch(messages[0]["id"]) is None):
                    return V6MetaSendResult("UNKNOWN")
                return V6MetaSendResult("ACCEPTED", messages[0]["id"])
        except urllib.error.HTTPError as exc:
            # Provider 4xx cannot be retried blindly; 429/5xx are UNKNOWN.
            # No raw response text, token or destination is ever returned.
            try: exc.close()
            except Exception: pass
            return V6MetaSendResult(
                "REJECTED" if 400 <= exc.code < 429 else "UNKNOWN")
        except Exception:
            return V6MetaSendResult("UNKNOWN")


