"""Integrate supplied READ transaction without changing policy/session authority.

No I/O on import. Only invoke with separately authorized private dependencies.
Reuses the stricter WRITE one-shot transport (no proxy/redirect, bounded total
POSIX deadline, duplicate-key JSON rejection); does not use original READ's
weaker transport. Official SDK is required for exchange; no substitutes.
"""
from datetime import datetime,timedelta,timezone
import json
import renew_read_once as original
import renew_write_once as write
from nexus_adaptacao.google_oauth_pg_storage import _unique_object


def exchange(old, env, transport):
    from google.oauth2 import _client
    from inspect import signature
    original.require('can_retry' in signature(_client.refresh_grant).parameters)
    # Validate the raw response before the SDK can normalize null/omitted fields.
    def guarded(*args,**kwargs):
        response=transport(*args,**kwargs)
        data=json.loads(response.data,object_pairs_hook=_unique_object)
        original.require(type(data) is dict)
        original.require('scope' not in data or (type(data['scope']) is str
            and len(data['scope'].split())==2 and set(data['scope'].split())==set(original.SCOPES)))
        original.require('refresh_token' not in data or (type(data['refresh_token']) is str
            and write._TOKEN.fullmatch(data['refresh_token']) is not None))
        return response
    token,refresh,expiry,data=_client.refresh_grant(guarded,original.ENDPOINT,old['refresh_token'],
        env['NEXUS_GOOGLE_CLIENT_ID'],env['NEXUS_GOOGLE_CLIENT_SECRET'],
        scopes=original.SCOPES,can_retry=False)
    original.require(type(data) is dict and data.get('token_type','').lower()=='bearer')
    original.require(type(data.get('expires_in')) is int and 120<data['expires_in']<=86400)
    original.require(type(expiry) is datetime)
    expiry=expiry.replace(tzinfo=timezone.utc) if expiry.tzinfo is None else expiry
    original.require(expiry>datetime.now(timezone.utc)+timedelta(minutes=2))
    for value in (token,refresh):
        original.require(type(value) is str and 32<=len(value)<=4096 and all(33<=ord(c)<=126 for c in value))
    original.require(old['granted_scopes']==original.SCOPES)
    return dict(old,access_token=token,refresh_token=refresh,expires_at=expiry.isoformat())


def run(conn,user,deps,payload,store,env):
    # Existing READ run preserves marker/CAS/reconciliation behavior. No retries.
    transport=write.OnceTransport()
    return original.run(conn,user,deps,payload,store,lambda old:exchange(old,env,transport))
