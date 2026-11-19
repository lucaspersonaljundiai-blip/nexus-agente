"""Classify already signature-verified Meta statuses without any effects.

None: not a status payload, leave to the durable click verifier.
True: exact test-line/recipient status-only payload, safe no-op ACK.
False: malformed, foreign or mixed status payload, never ACK or process clicks.
"""
import json
import re
import hashlib
import hmac

from .v6_exclusive_meta_line import WABA
_DELIVERY_STATES = {'delivered':'DELIVERED', 'read':'READ', 'played':'READ', 'failed':'FAILED'}


def _unique(pairs):
    if len(dict(pairs)) != len(pairs): raise ValueError()
    return dict(pairs)


def classify_status(raw, *, binding_json, waba_id=WABA):
    try:
        data=json.loads(raw,object_pairs_hook=_unique)
        # Search structurally so a mixed batch cannot hide a status from the
        # status-only validator and reach the click persistence path instead.
        def has_status(x):
            if type(x) is dict:
                return 'statuses' in x or any(has_status(v) for v in x.values())
            return type(x) is list and any(has_status(v) for v in x)
        if not has_status(data): return None
        binding=json.loads(binding_json,object_pairs_hook=_unique)
        phone,sender=binding['phone_id'],binding['sender']
        if (type(phone) is not str or not re.fullmatch(r'[1-9][0-9]{4,39}',phone)
                or type(sender) is not str or not re.fullmatch(r'[1-9][0-9]{9,14}',sender)):
            return False
        if type(data) is not dict or set(data)!={'object','entry'} or data['object']!='whatsapp_business_account':return False
        entries=data['entry']
        if type(entries) is not list or len(entries)!=1:return False
        entry=entries[0]
        if type(entry) is not dict or set(entry)!={'id','changes'} or entry['id']!=waba_id:return False
        changes=entry['changes']
        if type(changes) is not list or not 1<=len(changes)<=20:return False
        for change in changes:
            if type(change) is not dict or set(change)!={'field','value'} or change['field']!='messages':return False
            value=change['value']
            if type(value) is not dict or set(value)!={'messaging_product','metadata','statuses'} or value['messaging_product']!='whatsapp':return False
            metadata=value['metadata']
            if type(metadata) is not dict or metadata.get('phone_number_id')!=phone or set(metadata)-{'phone_number_id','display_phone_number'}:return False
            statuses=value['statuses']
            if type(statuses) is not list or not 1<=len(statuses)<=20:return False
            for status in statuses:
                if (type(status) is not dict or set(status)-{'id','status','timestamp','recipient_id','conversation','pricing','errors'}
                        or status.get('recipient_id')!=sender
                        or status.get('status') not in ('sent','delivered','read','failed')
                        or type(status.get('id')) is not str or not re.fullmatch(r'wamid\.[A-Za-z0-9_+/=.:-]{1,512}',status['id'])
                        or type(status.get('timestamp')) is not str or not re.fullmatch(r'[0-9]{1,20}',status['timestamp'])):return False
        return True
    except Exception:
        return False


def audit_records(raw, *, binding_json, digest_key):
    """Bound observations; never permission for booking or retry.

    Receipt HMAC matches the private outbox. No provider IDs, phone numbers,
    timestamps, error text or raw payloads leave this function. Replayed and
    out-of-order notifications remain separate observations, not final state.
    Caller must verify Meta's signature before invoking this function.
    """
    if (type(digest_key) is not bytes or len(digest_key) != 32
            or classify_status(raw, binding_json=binding_json) is not True):
        return ()
    data = json.loads(raw, object_pairs_hook=_unique)
    records = []
    for change in data['entry'][0]['changes']:
        for status in change['value']['statuses']:
            errors = status.get('errors', [])
            codes = set()
            if type(errors) is list:
                for error in errors[:20]:
                    if type(error) is dict:
                        code = error.get('code')
                        if type(code) is int and 0 <= code <= 9999999:
                            codes.add(code)
            digest = hmac.new(digest_key, b'v6-meta-receipt\0' +
                              status['id'].encode(), hashlib.sha256).hexdigest()
            records.append((status['status'].upper(), digest, tuple(sorted(codes))))
    return tuple(records)


def audio_delivery_records(raw, *, phone, sender, waba_id=WABA):
    """Extract bound receipt facts from an already signature-verified V8 envelope."""
    data = json.loads(raw, object_pairs_hook=_unique)
    result = []
    status_packet = False
    for entry in data['entry']:
        for change in entry['changes']:
            value = change['value']
            if 'statuses' not in value:
                continue
            status_packet = True
            if (entry.get('id') != waba_id or value['metadata'].get('phone_number_id') != phone
                    or value.get('messages')):
                raise ValueError('Foreign or mixed audio receipt')
            for item in value['statuses']:
                if type(item) is not dict:
                    continue
                recipient = item.get('recipient_id')
                message_id = item.get('id')
                stamp = item.get('timestamp')
                status = item.get('status')
                if (recipient not in (None, '', sender)
                        or type(status) is not str or status not in _DELIVERY_STATES
                        or type(message_id) is not str
                        or not re.fullmatch(r'wamid\.[A-Za-z0-9._:+/=-]{1,490}', message_id)
                        or type(stamp) is not str or not re.fullmatch(r'[0-9]{1,12}', stamp)):
                    continue
                # The outbox additionally binds the exact provider message ID
                # to the active sender, including callbacks without a phone.
                result.append((message_id, _DELIVERY_STATES[status]))
    if not status_packet:
        return None
    if any(change['value'].get('messages') for entry in data['entry'] for change in entry['changes']):
        raise ValueError('Mixed audio receipt')
    return tuple(result)
