"""Classify already signature-verified Meta statuses without any effects.

None: not a status payload, leave to the durable click verifier.
True: exact test-line/recipient status-only payload, safe no-op ACK.
False: malformed, foreign or mixed status payload, never ACK or process clicks.
"""
import json
import re

WABA='3490306064464716'


def _unique(pairs):
    if len(dict(pairs)) != len(pairs): raise ValueError()
    return dict(pairs)


def classify_status(raw, *, binding_json):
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
        if type(entry) is not dict or set(entry)!={'id','changes'} or entry['id']!=WABA:return False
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
