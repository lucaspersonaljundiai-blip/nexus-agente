#!/usr/bin/env python3
"""Prepared privileged WRITE refresh. Not authorization; no retry, no runtime ACL."""
import argparse
import secrets
import signal
from types import SimpleNamespace
from urllib.request import Request,build_opener,HTTPRedirectHandler,ProxyHandler
from urllib.error import HTTPError
from common import *
from common import _unique_object,_digest,_PURPOSE,_TOKEN
ENDPOINT='https://oauth2.googleapis.com/token'
SCOPES=list(WRITE_SCOPES)

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

class OnceTransport:
    """The SDK cannot send a second request; no redirect, proxy retry or logging."""
    def __init__(self):self.used=False
    def __call__(self,url,method='GET',body=None,headers=None,**kwargs):
        require(not self.used and url==ENDPOINT and method=='POST')
        require(type(body) is bytes and len(body)<=32768)
        self.used=True
        # POSIX/main-thread-only hard deadline, including a trickling response.
        # Refuse to interfere with an existing process timer.
        require(signal.getitimer(signal.ITIMER_REAL)==(0.0,0.0))
        previous=signal.getsignal(signal.SIGALRM)
        def deadline(*args):raise TimeoutError('bounded_provider_request')
        signal.signal(signal.SIGALRM,deadline)
        signal.setitimer(signal.ITIMER_REAL,12)
        response=None
        try:
            try:response=build_opener(ProxyHandler({}),NoRedirect()).open(Request(ENDPOINT,data=body,headers=dict(headers or {}),method='POST'),timeout=10)
            except HTTPError as err:response=err
            # Even error bodies never reach the SDK: no automatic retry/reauth.
            require(response.code==200)
            raw=response.read(65537);require(len(raw)<=65536)
            data=json.loads(raw,object_pairs_hook=_unique_object)
            require(type(data) is dict)
            return SimpleNamespace(status=200,data=raw,headers={})
        finally:
            signal.setitimer(signal.ITIMER_REAL,0)
            signal.signal(signal.SIGALRM,previous)
            if response is not None:response.close()


def exchange(old,env,transport):
    from google.oauth2 import _client
    # Existing Google SDK; this lower-level entry point explicitly disables retries.
    token,refresh,expiry,data=_client.refresh_grant(transport,ENDPOINT,old['refresh_token'],
        env['NEXUS_GOOGLE_CLIENT_ID'],env['NEXUS_GOOGLE_CLIENT_SECRET'],scopes=SCOPES,can_retry=False)
    require(type(data) is dict and data.get('token_type','').lower()=='bearer')
    scopes=data.get('scope')
    # Omitted scope means unchanged grant; request explicitly retained exact scope.
    require('scope' not in data or (type(scopes) is str and len(scopes.split())==2 and set(scopes.split())==set(SCOPES)))
    require('refresh_token' not in data or (type(data['refresh_token']) is str and _TOKEN.fullmatch(data['refresh_token']) is not None))
    require(type(data.get('expires_in')) is int and 120<data['expires_in']<=86400)
    require(type(expiry) is datetime)
    expiry=expiry.replace(tzinfo=timezone.utc) if expiry.tzinfo is None else expiry
    require(expiry>datetime.now(timezone.utc)+timedelta(minutes=2))
    for value in (token,refresh):require(type(value) is str and 32<=len(value)<=4096 and all(33<=ord(c)<=126 for c in value))
    result=dict(old,access_token=token,refresh_token=refresh,expires_at=expiry.isoformat())
    require(result['granted_scopes']==SCOPES)
    return result



def run(conn,user,deps,fields,vault,store,provider,client_id,*,early_refresh=None,profile=None,changes_enabled=False):
    marker_commit=False;marker_known=False;exchange_started=False;final_commit=False
    binding=vault._binding_fields(binding_fields(fields))
    owner=_digest(deps.index_key,'write-renewal-once-marker-v1',[secrets.token_hex(32)])
    try:
        with conn.cursor() as cur:
            metadata=custody(cur,user,changes_enabled=changes_enabled)
            cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s FOR UPDATE',(binding,))
            original=cur.fetchone();old,reference,expiry=vault._decode_fields(binding_fields(fields),original)
            # Existing client binding is mandatory for this private tool; do not infer it.
            require(old.get('oauth_client_id')==client_id)
            now=authority(cur,deps,store,fields,reference,profile=profile)
            if early_refresh is None:
                require(now>=expiry) # legacy default remains strictly expired-only
            else:
                from finite_refresh import FiniteRefreshApproval
                require(type(early_refresh) is FiniteRefreshApproval)
                require(early_refresh.policy_binding_hash==_digest(deps.index_key,
                    "google-write-policy-binding-v1",[fields[k] for k in POLICY_KEYS]))
                early_refresh.allows_due("write",now,expiry,binding)
            cur.execute('INSERT INTO nexus_google_write_oauth_v1.credential_locks(binding_hash,owner_hash) VALUES(%s,%s) ON CONFLICT DO NOTHING RETURNING binding_hash',(binding,owner))
            require(cur.fetchone()==(binding,))
        marker_commit=True;conn.commit();marker_known=True
        with conn.cursor() as cur:
            require(custody(cur,user,changes_enabled=changes_enabled)==metadata)
            checked=authority(cur,deps,store,fields,reference,profile=profile)
            if early_refresh is not None:early_refresh.check(checked,kind="write",locator=binding)
            cur.execute('SELECT owner_hash FROM nexus_google_write_oauth_v1.credential_locks WHERE binding_hash=%s FOR UPDATE',(binding,))
            row=cur.fetchone();require(row is not None and bytes(row[0])==owner)
            cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s FOR UPDATE',(binding,))
            require(cur.fetchone()==original)
            exchange_started=True
            updated=provider(dict(old))
            immutable=set(old)-{'access_token','refresh_token','expires_at'}
            require(type(updated) is dict and set(updated)==set(old) and all(updated[k]==old[k] for k in immutable))
            envelope=deps.cipher.seal(_PURPOSE,binding+reference,json.dumps(updated,sort_keys=True,separators=(',',':'),allow_nan=False).encode())
            decoded,_,expiry=vault._decode_fields(binding_fields(fields),(*original[:2],*envelope))
            now=authority(cur,deps,store,fields,reference,profile=profile);require(expiry>now+timedelta(seconds=180 if early_refresh is not None else 120))
            if early_refresh is not None:early_refresh.check(now,kind="write",locator=binding)
            require(custody(cur,user,changes_enabled=changes_enabled)==metadata)
            cur.execute('UPDATE nexus_google_write_oauth_v1.credentials SET key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s AND credential_ref=%s AND enrollment_hash=%s AND key_id=%s AND nonce=%s AND ciphertext=%s RETURNING binding_hash',(*envelope,binding,*original))
            require(cur.fetchone()==(binding,))
            cur.execute('DELETE FROM nexus_google_write_oauth_v1.credential_locks WHERE binding_hash=%s AND owner_hash=%s RETURNING binding_hash',(binding,owner))
            require(cur.fetchone()==(binding,))
            cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s',(binding,))
            require(vault._decode_fields(binding_fields(fields),cur.fetchone())[0]==updated)
            require(custody(cur,user,changes_enabled=changes_enabled)==metadata)
        if early_refresh is not None:
            with conn.cursor() as cur:
                cur.execute('SELECT clock_timestamp()')
                early_refresh.check(cur.fetchone()[0],kind='write',locator=binding)
        final_commit=True;conn.commit()
        return 'COMMITTED_EXACT_WRITE_RENEWAL'
    except Exception:
        try:conn.rollback()
        except Exception:pass
        if final_commit:return 'COMMIT_UNCERTAIN_DO_NOT_RETRY_PRIVATE_RECONCILIATION'
        if exchange_started:return 'PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY'
        if marker_known:return 'NO_EXCHANGE_LOCK_RETAINED_PRIVATE_RECONCILIATION'
        if marker_commit:return 'MARKER_COMMIT_UNCERTAIN_NO_EXCHANGE_DO_NOT_RETRY'
        return 'PRECHECK_FAILED_NO_EXCHANGE_NO_COMMIT_ATTEMPTED'


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--execute-approved-write-renewal',action='store_true')
    args=p.parse_args()
    if not args.execute_approved_write_renewal:
        print('NOT_EXECUTED_EXPLICIT_APPROVAL_REQUIRED');return 1
    conn=None
    try:
        from google.oauth2 import _client
        from inspect import signature
        require('can_retry' in signature(_client.refresh_grant).parameters)
        dsn,user,fields=configuration(os.environ)
        require(all(type(os.environ.get(k)) is str and 1<=len(os.environ[k])<=4096 for k in ('NEXUS_GOOGLE_CLIENT_ID','NEXUS_GOOGLE_CLIENT_SECRET')))
        deps,vault,store=dependencies(os.environ,dsn,lambda:None)
        conn=connect_private(dsn);transport=OnceTransport()
        status=run(conn,user,deps,fields,vault,store,lambda old:exchange(old,os.environ,transport),os.environ['NEXUS_GOOGLE_CLIENT_ID'])
    except Exception:status='PRECHECK_FAILED_NO_EXCHANGE_NO_COMMIT_ATTEMPTED'
    finally:
        if conn is not None:
            try:conn.close()
            except Exception:pass
    print(status);return 0 if status=='COMMITTED_EXACT_WRITE_RENEWAL' else 1
if __name__=='__main__':raise SystemExit(main())
