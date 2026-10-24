"""Default-off resource credential refresh, never enrollment or CREATE authority.

No route, scheduler or automatic retry. Trusted host must supply the actual current
session resolver and protected policy repository. Optional refreshed id_token is
DISCARDED, not consumed as identity/sign-in proof. Subject continuity comes from
the encrypted originally verified refresh token/client binding and authenticated
fixed token endpoint, not from newly asserted claims. Initial OIDC checks remain
unchanged. Existing credentials lacking original client metadata cannot refresh.

Policy checks are fresh snapshots, not a distributed lease with Google. Any
uncertain exchange/rotation or subsequent policy change keeps the persistent lock
for privileged reconciliation. No lock expiry/unlock endpoint is provided here.

Future deployment requires separately approved policy-column migration, protected
refresh_authorized rows and narrowly scoped vault UPDATE permission; NONE is
applied by this module. No background refresh or HTTP route is wired. Existing
access snapshots can outlive acquisition of a lock, so consumers still require
current policy and normal credential-expiry checks. This is not a grant/revocation
lease over an already running Calendar request.

Protocol basis: Google web-server OAuth offline refresh; RFC6749 sections 5.1/6;
OpenID Connect Core 12.2. Absent refresh id_token is legitimate; an included token
is ignored rather than subjected to enrollment nonce/at_hash requirements.
"""
from datetime import timedelta
import json
import secrets
import ssl
from pathlib import Path
from urllib.parse import urlencode
import urllib.request

from .google_gate import CalendarScope
from .google_oauth_official_exchange import GoogleWebClientSecret
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from .google_oauth_pg_storage import _digest, _unique_object
from .google_oauth_write_exchange import WRITE_SCOPES, _TOKEN, _aware
from .google_oauth_write_vault_pg import PostgresWriteCredentialVault, WriteStorageReceipt, _PURPOSE
from .google_write_policy_pg import PostgresWritePolicyRepository, CurrentWritePolicy

_TOKEN_URL='https://oauth2.googleapis.com/token'


class WriteRefreshRejected(PermissionError):pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):return None


def bounded_refresh_post(body):
    """One fixed HTTPS POST, no redirects/retries, bounded body/time, no logging."""
    try:
        request=urllib.request.Request(_TOKEN_URL,data=body,method='POST',
            headers={'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'})
        # Do not inherit proxy/debug settings or create_default_context's
        # SSLKEYLOGFILE side effect. Use platform trust paths, not env overrides.
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        paths=ssl.get_default_verify_paths()
        cafile=paths.openssl_cafile if Path(paths.openssl_cafile).is_file() else None
        capath=paths.openssl_capath if Path(paths.openssl_capath).is_dir() else None
        if cafile is None and capath is None:raise ValueError()
        context.load_verify_locations(cafile=cafile,capath=capath)
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),_NoRedirect,
            urllib.request.HTTPSHandler(debuglevel=0,context=context))
        with opener.open(request,timeout=10) as response:
            if response.status!=200:raise ValueError()
            raw=response.read(32769)
            if len(raw)>32768:raise ValueError()
            return raw
    except Exception:
        raise WriteRefreshRejected('WRITE refresh unavailable; reconcile before retry') from None


def _response(raw,old_refresh,started):
    if type(raw) is not bytes or not 1<=len(raw)<=32768:raise ValueError()
    data=json.loads(raw,object_pairs_hook=_unique_object)
    if type(data) is not dict or 'error' in data:raise ValueError()
    if data.get('token_type')!='Bearer':raise ValueError()
    lifetime=data.get('expires_in')
    if type(lifetime) is not int or not 300<lifetime<=86400:raise ValueError()
    access=data.get('access_token');refresh=data.get('refresh_token',old_refresh)
    if any(type(v) is not str or not _TOKEN.fullmatch(v) for v in (access,refresh)):raise ValueError()
    # RFC6749 sections 5.1/6: absent scope means unchanged explicit request.
    # If provided, require exact unique profile, including openid metadata.
    if 'scope' in data:
        scope=data['scope']
        if type(scope) is not str:raise ValueError()
        parts=scope.split(' ')
        if len(parts)!=len(WRITE_SCOPES) or set(parts)!=set(WRITE_SCOPES):raise ValueError()
    # Do not inspect/use id_token, nonce or granted_scopes as identity evidence.
    return access,refresh,started+timedelta(seconds=lifetime)


class GoogleWriteCredentialRefresh:
    def __init__(self,*,resolve_operator,policy_repository,credential_vault,client,
                 scope,expected_binding,clock,post=bounded_refresh_post,enabled=False):
        if (type(resolve_operator) is not GoogleOAuthOperatorSessionResolver
                or type(policy_repository) is not PostgresWritePolicyRepository
                or type(credential_vault) is not PostgresWriteCredentialVault
                or type(client) is not GoogleWebClientSecret or type(scope) is not CalendarScope
                or type(expected_binding) is not tuple or len(expected_binding)!=4
                or any(type(v) is not str or not v for v in expected_binding)
                or type(enabled) is not bool or not callable(clock) or not callable(post)):
            raise ValueError('Explicit trusted WRITE refresh dependencies required')
        self._resolve,self._policy,self._vault=resolve_operator,policy_repository,credential_vault
        self._client,self._scope,self._binding=client,scope,expected_binding
        self._clock,self._post,self._enabled=clock,post,enabled
    def __repr__(self):return 'GoogleWriteCredentialRefresh(<private dependencies>, no_grant=True)'

    def refresh(self,environ):
        """Internal supervised host operation; returns storage ACK only, no tokens."""
        try:
            if not self._enabled:raise ValueError()
            checked=_aware(self._clock());deadline=checked+timedelta(seconds=30)
            context=None;policy=None
            def recheck():
                nonlocal checked,context,policy
                current=self._resolve(environ)
                value=self._policy.load_policy(current,professional_id=self._scope.professional_id,
                    unit_id=self._scope.unit_id)
                if self._resolve(environ)!=current:raise ValueError()
                now=_aware(self._clock())
                if (type(value) is not CurrentWritePolicy or now<checked
                        or now>=min(deadline,current.expires_at,value.valid_until)
                        or self._binding!=(current.operator_id,current.clinic_id,current.calendar_id,current.expected_google_account)
                        or current.calendar_id!=self._scope.calendar_id
                        or (value.operator_id,value.clinic_id,value.calendar_id,value.google_account,
                            value.professional_id,value.unit_id)!=(*self._binding,self._scope.professional_id,self._scope.unit_id)
                        or value.refresh_authorized is not True or value.clinic_write_consented is not True
                        or value.paused is not False or value.revoked is not False
                        or (context is not None and context!=current)
                        or (policy is not None and policy!=value)):raise ValueError()
                context,policy,checked=current,value,now
            recheck()
            vault=self._vault;binding=vault._binding(context)
            with vault._db._tx() as cur:
                cur.execute('SELECT c.credential_ref,c.enrollment_hash,c.key_id,c.nonce,c.ciphertext '
                    'FROM nexus_google_write_oauth_v1.credentials c WHERE c.binding_hash=%s '
                    'AND NOT EXISTS (SELECT 1 FROM nexus_google_write_oauth_v1.credential_locks l '
                    'WHERE l.binding_hash=c.binding_hash)',(binding,))
                row=cur.fetchone()
            data,reference,expiry=vault._decode_row(context,row)
            if (reference.hex()!=policy.credential_ref or data.get('oauth_client_id')!=self._client.client_id
                    or checked+timedelta(minutes=5)<expiry):raise ValueError()
            recheck()
            owner=_digest(vault._index,'write-refresh-lock-owner-v1',[secrets.token_hex(32)])
            with vault._db._tx() as cur:
                cur.execute('INSERT INTO nexus_google_write_oauth_v1.credential_locks (binding_hash,owner_hash) '
                    'SELECT binding_hash,%s FROM nexus_google_write_oauth_v1.credentials '
                    'WHERE binding_hash=%s AND credential_ref=%s AND enrollment_hash=%s '
                    'AND key_id=%s AND nonce=%s AND ciphertext=%s '
                    'ON CONFLICT DO NOTHING RETURNING binding_hash',(owner,binding,*row))
                if cur.fetchone()!=(binding,):raise ValueError()
            # ACKed lock before provider. All later failures retain it, no retry.
            recheck()
            body=urlencode(dict(grant_type='refresh_token',client_id=self._client.client_id,
                client_secret=self._client.client_secret,refresh_token=data['refresh_token'],
                scope=' '.join(WRITE_SCOPES))).encode('ascii')
            request_started=checked
            raw=self._post(body)
            access,refresh,expiry=_response(raw,data['refresh_token'],request_started)
            recheck()
            if checked+timedelta(minutes=2)>=expiry:raise ValueError()
            data.update(access_token=access,refresh_token=refresh,expires_at=expiry.isoformat())
            envelope=vault._cipher.seal(_PURPOSE,binding+reference,
                json.dumps(data,sort_keys=True,separators=(',',':')).encode())
            recheck()
            with vault._db._tx() as cur:
                observed=vault._db._database_now(cur)
                if not checked<=observed<min(deadline,context.expires_at,policy.valid_until,
                                             expiry-timedelta(minutes=2)):raise ValueError()
                cur.execute('UPDATE nexus_google_write_oauth_v1.credentials SET key_id=%s,nonce=%s,ciphertext=%s '
                    'WHERE binding_hash=%s AND credential_ref=%s AND enrollment_hash=%s '
                    'AND key_id=%s AND nonce=%s AND ciphertext=%s '
                    'AND EXISTS (SELECT 1 FROM nexus_google_write_oauth_v1.credential_locks '
                    'WHERE binding_hash=%s AND owner_hash=%s) RETURNING credential_ref',
                    (*envelope,binding,*row,binding,owner))
                if cur.fetchone()!=(reference,):raise ValueError()
            checked=observed
        except Exception:
            raise WriteRefreshRejected('WRITE refresh unavailable; reconcile before retry') from None
        # Known CAS ACK must never be mislabeled as an unknown storage outcome.
        try:
            recheck()
            with vault._db._tx() as cur:
                cur.execute('DELETE FROM nexus_google_write_oauth_v1.credential_locks '
                    'WHERE binding_hash=%s AND owner_hash=%s RETURNING binding_hash',(binding,owner))
                if cur.fetchone()!=(binding,):raise ValueError()
            recheck()
            return WriteStorageReceipt(reference.hex(),True,False)
        except Exception:
            return WriteStorageReceipt(reference.hex(),True,True)
