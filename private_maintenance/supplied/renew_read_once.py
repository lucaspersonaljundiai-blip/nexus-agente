#!/usr/bin/env python3
"""Prepared privileged one-shot READ refresh. Explicit approval required; no retry."""
import argparse
import json
import os
import secrets
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError
import migrate
import provision_read_policy as policy_spec
from read_decoder import decode,READ

ENDPOINT='https://oauth2.googleapis.com/token'
SCOPES=[READ,'openid']
require=migrate.require

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

class OnceTransport:
    """The SDK cannot send a second request; no redirect, proxy retry or logging."""
    def __init__(self):self.used=False
    def __call__(self,url,method='GET',body=None,headers=None,**kwargs):
        require(not self.used and url==ENDPOINT and method=='POST')
        require(type(body) is bytes and len(body)<=32768)
        self.used=True
        response=None
        try:
            try:response=build_opener(NoRedirect()).open(Request(ENDPOINT,data=body,headers=dict(headers or {}),method='POST'),timeout=10)
            except HTTPError as err:response=err
            # Even error bodies never reach the SDK: no automatic retry/reauth.
            require(response.code==200)
            raw=response.read(65537);require(len(raw)<=65536)
            return SimpleNamespace(status=200,data=raw,headers={})
        finally:
            if response is not None:response.close()


def exchange(old,env,transport):
    from google.oauth2 import _client
    # Existing Google SDK; this lower-level entry point explicitly disables retries.
    token,refresh,expiry,data=_client.refresh_grant(transport,ENDPOINT,old['refresh_token'],
        env['NEXUS_GOOGLE_CLIENT_ID'],env['NEXUS_GOOGLE_CLIENT_SECRET'],scopes=SCOPES,can_retry=False)
    require(type(data) is dict and data.get('token_type','').lower()=='bearer')
    scopes=data.get('scope')
    # Omitted scope means unchanged grant; request explicitly retained exact scope.
    require(scopes is None or (type(scopes) is str and len(scopes.split())==2 and set(scopes.split())==set(SCOPES)))
    require(type(data.get('expires_in')) is int and 120<data['expires_in']<=86400)
    require(type(expiry) is datetime)
    expiry=expiry.replace(tzinfo=timezone.utc) if expiry.tzinfo is None else expiry
    require(expiry>datetime.now(timezone.utc)+timedelta(minutes=2))
    for value in (token,refresh):require(type(value) is str and 32<=len(value)<=4096 and all(33<=ord(c)<=126 for c in value))
    result=dict(old,access_token=token,refresh_token=refresh,expires_at=expiry.isoformat())
    require(result['granted_scopes']==SCOPES)
    return result


def custody(cur,user,readonly=False):
    cur.execute('''SELECT current_database()=%s,current_user=%s,session_user=current_user,
      current_user<>%s,(SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()),
      current_setting('transaction_read_only')=%s ''',(migrate.DB,user,migrate.ROLE,'on' if readonly else 'off'))
    require(cur.fetchone()==(True,)*6)
    cur.execute('''SELECT c.relname,c.relowner,c.relacl::text,n.nspacl::text,
      c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user),
      NOT EXISTS(SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid=c.oid AND NOT t.tgisinternal),
      (SELECT string_agg(a.attname||':'||coalesce(a.attacl::text,''),',' ORDER BY a.attnum)
        FROM pg_catalog.pg_attribute a WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped)
      FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='nexus_oauth_v1' AND c.relname IN ('tokens','enrollment_locks') ORDER BY c.relname''')
    rows=cur.fetchall();require(len(rows)==2 and [r[0] for r in rows]==['enrollment_locks','tokens'])
    require(all(r[4] is True and r[5] is True for r in rows))
    return rows


def authorize(cur,deps,payload,store,*,locking=True,profile=None):
    from nexus_adaptacao.google_oauth_pg_storage import _digest,_unique_object
    from policy_profile import expected_expiry,check_time
    subject=store._index('subject',['https://accounts.google.com',payload['google_account']])
    cur.execute('SELECT clinic_hash,active,key_id,nonce,ciphertext FROM nexus_operator_v1.principals WHERE subject_hash=%s'+(' FOR SHARE' if locking else ''),(subject,))
    row=cur.fetchone();require(row is not None and row[1] is True)
    principal=store._open('operator-principal',subject,row[2:])
    require(principal==dict(issuer='https://accounts.google.com',subject=payload['google_account'],operator_id=payload['operator_id'],clinic_id=payload['clinic_id'],calendar_id=payload['calendar_id'],google_link_authorized=True))
    require(bytes(row[0])==store._index('clinic',[payload['clinic_id']]))
    locator=_digest(deps.index_key,'calendar-read-policy-binding',[payload[k] for k in ('operator_id','clinic_id','calendar_id','google_account')])
    cur.execute('SELECT valid_until,read_authorized,clinic_consented,paused,revoked,key_id,nonce,ciphertext,clock_timestamp() FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s'+(' FOR SHARE' if locking else ''),(locator,))
    row=cur.fetchone();require(row is not None and row[0]==expected_expiry(profile) and tuple(row[1:5])==(True,True,False,False) and row[8]+timedelta(seconds=60)<row[0])
    require(json.loads(deps.cipher.open('calendar-read-policy',locator,row[5:8]),object_pairs_hook=_unique_object)==payload)
    if profile is not None:check_time(row[8],profile)
    return row[8]


def run(conn,user,deps,payload,store,provider,*,early_refresh=None,profile=None):
    from nexus_adaptacao.google_oauth_pg_storage import _binding,_digest
    from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
    marker_commit=False;marker_known=False;exchange_started=False;final_commit=False
    locator=_binding(VerifiedAccountBinding(payload['clinic_id'],payload['calendar_id'],payload['google_account']),deps.index_key)
    owner=_digest(deps.index_key,'read-renewal-once-marker',[secrets.token_hex(32)])
    try:
        with conn.cursor() as cur:
            metadata=custody(cur,user);now=authorize(cur,deps,payload,store,profile=profile)
            cur.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s FOR UPDATE',(locator,))
            original=cur.fetchone();old,expiry=decode(deps.cipher,locator,original,payload)
            if early_refresh is None:
                require(now+timedelta(minutes=2)>=expiry)
            else:
                from finite_refresh import FiniteRefreshApproval
                require(type(early_refresh) is FiniteRefreshApproval)
                early_refresh.allows_due("read",now,expiry,locator)
            cur.execute('INSERT INTO nexus_oauth_v1.enrollment_locks(binding_hash,owner_hash) VALUES(%s,%s) ON CONFLICT DO NOTHING RETURNING binding_hash',(locator,owner))
            require(cur.fetchone() is not None)
        marker_commit=True;conn.commit();marker_known=True
        # Durable marker intentionally survives any interruption after this point.
        with conn.cursor() as cur:
            require(custody(cur,user)==metadata);checked=authorize(cur,deps,payload,store,profile=profile)
            if early_refresh is not None:early_refresh.check(checked,kind="read",locator=locator)
            cur.execute('SELECT owner_hash FROM nexus_oauth_v1.enrollment_locks WHERE binding_hash=%s FOR UPDATE',(locator,))
            row=cur.fetchone();require(row is not None and bytes(row[0])==owner)
            cur.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s FOR UPDATE',(locator,))
            require(cur.fetchone()==original)
            exchange_started=True
            updated=provider(old)
            require(set(updated)==set(old) and all(updated[k]==old[k] for k in ('clinic_id','calendar_id','google_account','granted_scopes')))
            raw=json.dumps(updated,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
            envelope=deps.cipher.seal('tokens',locator,raw)
            _,expiry=decode(deps.cipher,locator,envelope,payload)
            now=authorize(cur,deps,payload,store,profile=profile);require(expiry>now+timedelta(seconds=180 if early_refresh is not None else 120))
            if early_refresh is not None:early_refresh.check(now,kind="read",locator=locator)
            require(custody(cur,user)==metadata)
            cur.execute('UPDATE nexus_oauth_v1.tokens SET key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s AND key_id=%s AND nonce=%s AND ciphertext=%s RETURNING binding_hash',(*envelope,locator,*original))
            require(cur.fetchone() is not None)
            cur.execute('DELETE FROM nexus_oauth_v1.enrollment_locks WHERE binding_hash=%s AND owner_hash=%s RETURNING binding_hash',(locator,owner))
            require(cur.fetchone() is not None)
            cur.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s',(locator,))
            readback=cur.fetchone();require(decode(deps.cipher,locator,readback,payload)[0]==updated)
            require(custody(cur,user)==metadata)
        if early_refresh is not None:
            with conn.cursor() as cur:
                cur.execute('SELECT clock_timestamp()')
                early_refresh.check(cur.fetchone()[0],kind='read',locator=locator)
        final_commit=True;conn.commit()
        return 'COMMITTED_EXACT_READ_RENEWAL'
    except Exception:
        try:conn.rollback()
        except Exception:pass
        if final_commit:return 'COMMIT_UNCERTAIN_DO_NOT_RETRY_PRIVATE_RECONCILIATION'
        if exchange_started:return 'PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY'
        if marker_known:return 'NO_EXCHANGE_LOCK_RETAINED_PRIVATE_RECONCILIATION'
        if marker_commit:return 'MARKER_COMMIT_UNCERTAIN_NO_EXCHANGE_DO_NOT_RETRY'
        return 'PRECHECK_FAILED_NO_EXCHANGE_NO_COMMIT_ATTEMPTED'


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--execute-approved-read-renewal',action='store_true');args=p.parse_args()
    if not args.execute_approved_read_renewal:print('NOT_EXECUTED_EXPLICIT_APPROVAL_REQUIRED');return 1
    conn=None
    try:
        from google.oauth2 import _client
        from inspect import signature
        require("can_retry" in signature(_client.refresh_grant).parameters)
        payload=policy_spec.payload_from_env(os.environ)
        dsn=os.environ['NEXUS_META_POSTGRES_DSN'];user=migrate.validate_dsn(dsn)
        require(all(type(os.environ.get(k)) is str and 1<=len(os.environ[k])<=4096 for k in ('NEXUS_GOOGLE_CLIENT_ID','NEXUS_GOOGLE_CLIENT_SECRET')))
        from nexus_adaptacao.google_integration_runtime import build_storage_dependencies
        from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
        from nexus_adaptacao.google_service_scram_pg import connect_service
        def connect():return connect_service(dsn,sslmode='require',connect_timeout=5,autocommit=False,options='-c statement_timeout=5000 -c lock_timeout=2000 -c idle_in_transaction_session_timeout=30000')
        deps=build_storage_dependencies(os.environ,connect=connect,dsn=dsn)
        store=PostgresOperatorLoginStore(connect,deps.cipher,index_key=deps.index_key)
        conn=connect();transport=OnceTransport()
        status=run(conn,user,deps,payload,store,lambda old:exchange(old,os.environ,transport))
    except Exception:status='PRECHECK_FAILED_NO_EXCHANGE_NO_COMMIT_ATTEMPTED'
    finally:
        if conn is not None:
            try:conn.close()
            except Exception:pass
    print(status);return 0 if status=='COMMITTED_EXACT_READ_RENEWAL' else 1
if __name__=='__main__':raise SystemExit(main())
