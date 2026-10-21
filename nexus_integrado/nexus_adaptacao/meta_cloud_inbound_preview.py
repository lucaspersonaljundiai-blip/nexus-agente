"""Signed WhatsApp Cloud webhook preview — no ACK, no persistence, no actions.

Handles a single provider message in volatile memory after HMAC verification
and explicit per-clinic phone routing. These fields are *sensitive* and must
never be logged or returned to a public endpoint.

Do NOT HTTP-200 a real Meta webhook using this preview: a durable encrypted
inbox and authenticated idempotent consumer are still missing. Never interpret
one button/list click as a confirmed booking.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re

from .integration_envelope import (
    inspect_signed_webhook, _reject_duplicate_json_fields,
)

_PHONE = re.compile(r'[0-9]{8,15}\Z')
_WAMID = re.compile(r'wamid\.[A-Za-z0-9_.:/+=-]{4,512}\Z')
_ACTION = re.compile(r'[A-Za-z0-9_.:-]{1,256}\Z')
_TS = re.compile(r'[0-9]{10,11}\Z')


@dataclass(frozen=True)
class MetaInboundPreview:
    clinic_id: str
    kind: str
    sender_wa_id: str = field(repr=False)
    message_id: str = field(repr=False)
    timestamp: int
    text_or_choice: str = field(repr=False)
    outbound_context_id: str | None = field(repr=False)
    verified_signature: bool = True
    requires_patient_binding: bool = True
    requires_second_click_for_booking: bool = True
    durable_inbox_written: bool = False
    may_ack_provider: bool = False
    bookings_confirmed: int = 0

    def safe_summary(self):
        return {
            'clinic_id':self.clinic_id,
            'kind':self.kind,
            'verified_signature':self.verified_signature,
            'requires_patient_binding':self.requires_patient_binding,
            'requires_second_click_for_booking':True,
            'durable_inbox_written':False,
            'may_ack_provider':False,
            'bookings_confirmed':0,
            'messages_sent':0,
        }

    def __repr__(self):
        return ('MetaInboundPreview(kind={!r}, verified_signature=True, '
                'durable_inbox_written=False, may_ack_provider=False)').format(
                    self.kind)


def preview_signed_meta_inbound(raw: bytes, signature: str, *,
                                app_secret: bytes,
                                clinic_phone_ids: dict[str,str]) -> MetaInboundPreview:
    """Inspect Meta-like inbound; do not persist/send/ACK.

    Webhook messages may contain PII. The caller MUST keep the returned object
    ephemeral and use a separately approved encrypted ingress to process real
    customers. Signature checking precedes all JSON parsing here.
    """
    validated=inspect_signed_webhook(
        raw,signature,app_secret=app_secret,
        clinic_phone_ids=clinic_phone_ids)
    try:
        def bad_constant(_value):
            raise ValueError('Invalid JSON constant')
        doc=json.loads(raw,object_pairs_hook=_reject_duplicate_json_fields,
                       parse_constant=bad_constant)
        if (type(doc) is not dict or
                type(doc.get('entry')) is not list or len(doc['entry'])!=1):
            raise ValueError('Batch unsupported')
        entry=doc['entry'][0]
        changes=entry['changes']
        if type(changes) is not list or len(changes)!=1:
            raise ValueError('Batch unsupported')
        change=changes[0]
        if change['field']!='messages':
            raise ValueError('Unsupported change')
        value=change['value']
        if ('statuses' in value or
                type(value.get('messages')) is not list or
                len(value['messages'])!=1):
            raise ValueError('No mixed statuses or batches')
        message=value['messages'][0]
        if type(message) is not dict:
            raise ValueError('Invalid message')
        sender=message['from']
        msg_id=message['id']
        timestamp=message['timestamp']
        if (type(sender) is not str or not _PHONE.fullmatch(sender) or
                type(msg_id) is not str or not _WAMID.fullmatch(msg_id) or
                type(timestamp) is not str or not _TS.fullmatch(timestamp)):
            raise ValueError('Invalid source/identity')
        kind=message['type']
        if kind=='text':
            content=message['text']['body']
            if type(content) is not str or not 1<=len(content)<=4096:
                raise ValueError('Invalid text')
            context=None
        elif kind=='interactive':
            interactive=message['interactive']
            subkind=interactive['type']
            if subkind not in ('button_reply','list_reply'):
                raise ValueError('Interactive type unsupported')
            context=message['context']['id']
            if type(context) is not str or not _WAMID.fullmatch(context):
                raise ValueError('Unbound interactive context')
            selection=interactive[subkind]['id']
            if type(selection) is not str or not _ACTION.fullmatch(selection):
                raise ValueError('Invalid interactive choice')
            kind=subkind
            content=selection
        else:
            # Unsupported media must be routed for review by an eventual
            # durable worker. It is NOT safe to silently ACK or lose it.
            raise ValueError('Unsupported inbound kind')
        if validated['item_count'] != 1:
            raise ValueError('Ambiguous item count')
        return MetaInboundPreview(
            clinic_id=validated['clinic_id'],kind=kind,
            sender_wa_id=sender,message_id=msg_id,timestamp=int(timestamp),
            text_or_choice=content,outbound_context_id=context)
    except (KeyError,IndexError,TypeError,AttributeError,ValueError,
            UnicodeDecodeError,json.JSONDecodeError):
        raise ValueError('Signed WhatsApp callback unsupported or malformed') from None
