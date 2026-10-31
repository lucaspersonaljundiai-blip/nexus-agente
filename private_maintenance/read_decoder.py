"""Isolated strict decoder compatible with supplied READ decoder/vault schema.

The original check_read_expiry.py is retained in supplied/. This isolated
decode/READ export avoids importing its unrelated diagnose_read_storage CLI.
It deliberately accepts expired credentials for supervised renewal inspection.
"""
import json
from datetime import datetime
from nexus_adaptacao.google_oauth_pg_storage import _unique_object

READ='https://www.googleapis.com/auth/calendar.events.readonly'


def decode(cipher, locator, envelope, payload):
    try:
        if type(envelope) not in (tuple,list) or len(envelope)!=3:raise ValueError()
        raw=cipher.open('tokens',locator,envelope)
        if type(raw) is not bytes or len(raw)>65536:raise ValueError()
        data=json.loads(raw,object_pairs_hook=_unique_object)
        if type(data) is not dict or set(data)!={'clinic_id','calendar_id','google_account',
                'access_token','refresh_token','expires_at','granted_scopes'}:raise ValueError()
        if any(type(data[k]) is not str or data[k]!=payload[k]
               for k in ('clinic_id','calendar_id','google_account')):raise ValueError()
        if type(data['granted_scopes']) is not list or data['granted_scopes']!=[READ,'openid']:raise ValueError()
        for k in ('access_token','refresh_token'):
            if type(data[k]) is not str or not 32<=len(data[k])<=4096 or any(not 33<=ord(c)<=126 for c in data[k]):raise ValueError()
        if type(data['expires_at']) is not str:raise ValueError()
        expires=datetime.fromisoformat(data['expires_at'])
        if expires.tzinfo is None or expires.utcoffset() is None:raise ValueError()
        return data,expires
    except Exception:
        raise PermissionError('READ credential unavailable') from None
