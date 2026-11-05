"""SELECT-only source and bounded Google refresh transport for operator READ.

No schema, grant, durable token write, OAuth consent or provider call on build.
The caller must revalidate session/policy around every use. This source also
checks current enrollment locks and the historical refresh fence on each read.
"""
from datetime import datetime
import json
from urllib.parse import urlencode
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

from .google_oauth_backend_http import VerifiedAccountBinding, _aware
from .google_oauth_pg_storage import PostgresOAuthStorage, StoredGoogleReadCredential, _digest, _unique_object
from .google_oauth_official_exchange import _CLIENT_SECRET
from .google_oauth_readonly_preflight import _CLIENT
from .google_read_refresh_memory import ReadRefreshSource

READ = 'https://www.googleapis.com/auth/calendar.events.readonly'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
FIELDS = {'clinic_id','calendar_id','google_account','access_token','refresh_token','expires_at','granted_scopes'}
CUSTODY = """SELECT current_user,session_user,
 t.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user),
 pg_catalog.has_table_privilege(current_user,t.oid,'UPDATE,DELETE,TRUNCATE'),
 pg_catalog.has_any_column_privilege(current_user,t.oid,'UPDATE'),
 pg_catalog.pg_has_role(current_user,t.relowner,'MEMBER')
 FROM pg_catalog.pg_class t WHERE t.oid='nexus_oauth_v1.tokens'::regclass"""
SOURCE = """SELECT t.key_id,t.nonce,t.ciphertext FROM nexus_oauth_v1.tokens t
 WHERE t.binding_hash=%s
 AND NOT EXISTS(SELECT 1 FROM nexus_oauth_v1.enrollment_locks l WHERE l.binding_hash=t.binding_hash)
 AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.fences f
                WHERE f.group_id=t.binding_hash AND f.state<>'CLOSED')
 AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations o WHERE o.group_id=t.binding_hash)"""


def token(value):
    return type(value) is str and 32 <= len(value) <= 4096 and all(33 <= ord(c) <= 126 for c in value)


class PostgresReadRefreshSource:
    def __init__(self, vault):
        if type(vault) is not PostgresOAuthStorage or vault.identity_profile_enabled is not True:
            raise ValueError('Explicit identity-profile READ vault required')
        self._vault = vault

    def __repr__(self): return 'PostgresReadRefreshSource(<protected>)'

    def __call__(self, binding):
        try:
            if type(binding) is not VerifiedAccountBinding:
                raise ValueError()
            if any(type(v) is not str or not 1 <= len(v) <= 512
                   or any(ord(c) < 33 or ord(c) == 127 for c in v)
                   for v in (binding.clinic_id,binding.calendar_id,binding.google_account)):
                raise ValueError()
            vault = self._vault
            before = _aware(vault._clock())
            locator = vault._binding(binding)
            with vault._tx() as cur:
                cur.execute(CUSTODY)
                if cur.fetchone() != ('nexus_pilot_runtime_v1','nexus_pilot_runtime_v1',False,False,False,False):
                    raise ValueError()
                cur.execute(SOURCE,(locator,))
                row = cur.fetchone()
                if row is None or len(row) != 3 or cur.fetchone() is not None:
                    raise ValueError()
            raw = vault._cipher.open('tokens',locator,row)
            if type(raw) is not bytes or len(raw) > 65536:
                raise ValueError()
            data = json.loads(raw,object_pairs_hook=_unique_object)
            if type(data) is not dict or set(data) != FIELDS:
                raise ValueError()
            if any(type(data[k]) is not str or data[k] != getattr(binding,k)
                   for k in ('clinic_id','calendar_id','google_account')):
                raise ValueError()
            if data['granted_scopes'] != [READ,'openid'] or not all(token(data[k]) for k in ('access_token','refresh_token')):
                raise ValueError()
            if type(data['expires_at']) is not str:
                raise ValueError()
            expiry = _aware(datetime.fromisoformat(data['expires_at']))
            if _aware(vault._clock()) < before:
                raise ValueError()
            ref = _digest(vault._index_key,'calendar-read-envelope-reference-v1',
                [locator.hex(),row[0],bytes(row[1]).hex(),bytes(row[2]).hex()]).hex()
            credential = StoredGoogleReadCredential(binding.clinic_id,binding.calendar_id,binding.google_account,
                data['access_token'],expiry,(READ,'openid'),ref)
            return ReadRefreshSource(credential,data['refresh_token'])
        except Exception:
            raise PermissionError('READ refresh source unavailable') from None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None


class GoogleReadTokenExchange:
    """One fixed-origin POST; no proxy, redirects, retries or sensitive errors."""
    def __init__(self, *, client_id, client_secret, guard):
        if (type(client_id) is not str or not _CLIENT.fullmatch(client_id)
                or type(client_secret) is not str or not _CLIENT_SECRET.fullmatch(client_secret)
                or not callable(guard)):
            raise ValueError('Explicit Google READ refresh client required')
        self._client_id,self._client_secret,self._guard = client_id,client_secret,guard

    def __repr__(self): return 'GoogleReadTokenExchange(<protected>)'

    def __call__(self, *, refresh_token):
        try:
            self._guard()
            if not token(refresh_token): raise ValueError()
            body = urlencode({'client_id':self._client_id,'client_secret':self._client_secret,
                'grant_type':'refresh_token','refresh_token':refresh_token}).encode('ascii')
            request = Request(TOKEN_URL,data=body,method='POST',headers={
                'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'})
            opener = build_opener(ProxyHandler({}),_NoRedirect())
            with opener.open(request,timeout=10) as response:
                if response.status != 200: raise ValueError()
                raw = response.read(65537)
            if len(raw) > 65536: raise ValueError()
            result = json.loads(raw,object_pairs_hook=_unique_object)
            if type(result) is not dict: raise ValueError()
            # Return a parsed response even if configuration changed in flight:
            # the wrapper retains unexpected rotation before its mandatory
            # post-exchange authorization/source checks reject the result.
            return result
        except Exception:
            raise PermissionError('Google READ refresh unavailable') from None
