#!/usr/bin/env python3
"""Private read-only checker. Never prints account, tokens, dates or envelopes."""
import os
from datetime import timedelta
from common import *

def inspect(conn,deps,vault,store,fields):
    binding=vault._binding_fields(binding_fields(fields))
    with conn.cursor() as cur:
        principal(cur,store,fields,False)
        cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s',(binding,))
        data,reference,expiry=vault._decode_fields(binding_fields(fields),cur.fetchone())
        p=policy(cur,deps,fields,reference)
        cur.execute('SELECT clock_timestamp(),NOT EXISTS(SELECT 1 FROM nexus_google_write_oauth_v1.credential_locks WHERE binding_hash=%s)',(binding,))
        now,unlocked=cur.fetchone()
        return dict(credential_exact=True,expired=now>=expiry,within_two_minute_cutoff=now<expiry<=now+timedelta(minutes=2),renewal_needed=expiry<=now+timedelta(minutes=2),credential_lock_absent=unlocked is True,policy_current=now<p.valid_until,refresh_authorized=p.refresh_authorized,create_authorized=p.create_authorized,policy_paused=p.paused,policy_revoked=p.revoked)

def main():
    conn=None;out={'expiry_check_completed':False}
    try:
        dsn,user,fields=configuration(os.environ)
        deps,vault,store=dependencies(os.environ,dsn,lambda:None)
        conn=connect_private(dsn,True)
        with conn.cursor() as cur:custody(cur,user,True)
        out.update(inspect(conn,deps,vault,store,fields));out['expiry_check_completed']=True
    except Exception:out={'expiry_check_completed':False}
    finally:
        if conn is not None:
            try:conn.rollback()
            except Exception:out={'expiry_check_completed':False}
            try:conn.close()
            except Exception:pass
    for k,v in out.items():print(k+'='+str(v).lower())
    return 0 if out['expiry_check_completed'] else 1
if __name__=='__main__':raise SystemExit(main())
