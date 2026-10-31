#!/usr/bin/env python3
"""Private READ credential expiry metadata. No provider I/O, writes or values."""
import json
import os
from datetime import datetime,timedelta,timezone
import diagnose_read_storage as d

READ='https://www.googleapis.com/auth/calendar.events.readonly'
FIELDS={'clinic_id','calendar_id','google_account','access_token','refresh_token','expires_at','granted_scopes'}

def decode(cipher,locator,row,binding):
    from nexus_adaptacao.google_oauth_pg_storage import _unique_object
    if row is None or len(row)!=3:raise ValueError()
    raw=cipher.open('tokens',locator,row)
    if type(raw) is not bytes or len(raw)>65536:raise ValueError()
    data=json.loads(raw,object_pairs_hook=_unique_object)
    if type(data) is not dict or set(data)!=FIELDS:raise ValueError()
    if any(data[k]!=binding[k] for k in ('clinic_id','calendar_id','google_account')):raise ValueError()
    if data['granted_scopes']!=[READ,'openid']:raise ValueError()
    for k in ('access_token','refresh_token'):
        if type(data[k]) is not str or not 32<=len(data[k])<=4096 or any(not 33<=ord(c)<=126 for c in data[k]):raise ValueError()
    expiry=datetime.fromisoformat(data['expires_at'])
    if expiry.tzinfo is None or expiry.utcoffset() is None:raise ValueError()
    return data,expiry


def inspect(conn,deps,binding):
    from nexus_adaptacao.google_oauth_pg_storage import _binding
    from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
    locator=_binding(VerifiedAccountBinding(binding['clinic_id'],binding['calendar_id'],binding['google_account']),deps.index_key)
    out={'credential_exact':False,'expired':False,'within_two_minute_cutoff':False,'renewal_needed':False,'enrollment_lock_absent':False}
    with conn.cursor() as cur:
        cur.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s',(locator,));row=cur.fetchone()
        data,expiry=decode(deps.cipher,locator,row,binding)
        cur.execute('SELECT clock_timestamp(),NOT EXISTS(SELECT 1 FROM nexus_oauth_v1.enrollment_locks WHERE binding_hash=%s)',(locator,))
        now,unlocked=cur.fetchone();del data
        out.update(credential_exact=True,expired=now>=expiry,within_two_minute_cutoff=now<expiry<=now+timedelta(minutes=2),renewal_needed=now+timedelta(minutes=2)>=expiry,enrollment_lock_absent=unlocked is True)
    return out


def main():
    c=None;out={'expiry_check_completed':False}
    try:
        dsn,binding=d.configuration(os.environ)
        from nexus_adaptacao.google_integration_runtime import build_storage_dependencies
        from nexus_adaptacao.google_service_scram_pg import connect_service
        c=connect_service(dsn,sslmode='require',connect_timeout=5,autocommit=False,options='-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=2000')
        with c.cursor() as cur:
            cur.execute("SELECT current_database()=%s,current_user=%s,current_setting('transaction_read_only')='on',(SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid())",(d.DB,d.ROLE))
            if cur.fetchone()!=(True,)*4:raise ValueError()
        deps=build_storage_dependencies(os.environ,connect=lambda:None,dsn=dsn)
        out.update(inspect(c,deps,binding));out['expiry_check_completed']=True
    except Exception:pass
    finally:
        if c is not None:
            try:c.rollback()
            except Exception:out={'expiry_check_completed':False}
            try:c.close()
            except Exception:pass
    for k,v in out.items():print(k+'='+str(v).lower())
    return 0 if out['expiry_check_completed'] else 1
if __name__=='__main__':raise SystemExit(main())
