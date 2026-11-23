"""Explicit private one-attempt refresh of the existing expired V6 credential.

No DDL, Calendar request, scope expansion or run activation. A persistent
credential lock commits before the only OAuth POST. Unknown provider/storage
outcomes keep that lock; an uncertain unlock requires reconciliation, never
rerunning the refresh. Success restores refresh=false and releases
only this attempt's lock after independent encrypted credential readback.
"""
from contextlib import contextmanager
from datetime import datetime,timezone,timedelta
import json
import os
import re
import secrets
import urllib.request
from urllib.parse import urlencode

OAUTH='nexus_v6_google_write_oauth_v1'
POLICY='nexus_v6_google_write_policy_v1.policies'


def updated_payload(old,response,now):
    from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
    if (type(response) is not dict or set(response)-{'access_token','expires_in','scope','token_type','refresh_token','id_token','refresh_token_expires_in'}
            or response.get('token_type','').lower()!='bearer'
            or type(response.get('expires_in')) is not int or not 300<response['expires_in']<=7200
            or tuple(old.get('granted_scopes',()))!=WRITE_SCOPES
            or ('scope' in response and (type(response['scope']) is not str
                or len(response['scope'].split())!=len(WRITE_SCOPES)
                or set(response['scope'].split())!=set(WRITE_SCOPES)))):
        raise ValueError('Exact original scope response required')
    # Optional Google time-based-access metadata is not a new grant or a
    # policy extension. Ignore it after type/bounds validation.
    if 'refresh_token_expires_in' in response and (
            type(response['refresh_token_expires_in']) is not int
            or not 60<response['refresh_token_expires_in']<=315576000):
        raise ValueError('Refresh lifetime metadata unavailable')
    access=response.get('access_token');refresh=response.get('refresh_token',old['refresh_token'])
    if any(type(v) is not str or not re.fullmatch(r'[!-~]{20,8192}',v) for v in (access,refresh)):
        raise ValueError('Invalid private token response')
    return old|{'access_token':access,'refresh_token':refresh,
                'expires_at':(now+timedelta(seconds=response['expires_in'])).isoformat()}


def refresh_once(old,client_id,client_secret):
    from nexus_integrado.nexus_adaptacao.operator_whatsapp_send import _NoRedirect
    from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import _unique_object
    if old.get('oauth_client_id')!=client_id:raise ValueError()
    req=urllib.request.Request('https://oauth2.googleapis.com/token',method='POST',
        data=urlencode({'grant_type':'refresh_token','refresh_token':old['refresh_token'],
                        'client_id':client_id,'client_secret':client_secret}).encode(),
        headers={'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'})
    with urllib.request.build_opener(_NoRedirect()).open(req,timeout=8) as response:
        raw=response.read(32769)
        if response.status!=200 or len(raw)>32768:raise ValueError()
        return json.loads(raw,object_pairs_hook=_unique_object)


class V6PrivateWriteRefreshOnce:
    def __init__(self,*,connect,vault,cipher,fields,policy_fields,locator,client_id,client_secret):
        if (vault._storage.name!='v6-isolated-v1' or vault._cipher is not cipher
                or type(client_id) is not str or not re.fullmatch(r'[A-Za-z0-9._-]{10,250}\.apps\.googleusercontent\.com',client_id)
                or type(client_secret) is not str or not re.fullmatch(r'[!-~]{1,4096}',client_secret)):
            raise ValueError()
        self.connect,self.vault,self.cipher=connect,vault,cipher
        self.fields,self.locator=fields,locator
        self.policy_fields=policy_fields
        self.client_id,self.secret=client_id,client_secret
        self.binding=vault._binding_fields(fields)
        self.owner=secrets.token_bytes(32)
        self.started=False;self.claim_attempted=False;self.provider_called=False

    @contextmanager
    def tx(self):
        conn=self.connect()
        try:
            if conn.autocommit is not False:raise ValueError()
            with conn.cursor() as cur:
                cur.execute('SELECT current_database(),current_user,session_user')
                if cur.fetchone()!=('nexus_whatsapp_inbox_teste','nexus_inbox_teste','nexus_inbox_teste'):raise ValueError()
                cur.execute("SET LOCAL statement_timeout='5s'; SET LOCAL lock_timeout='2s'; SET LOCAL transaction_timeout='25s'")
                cur.execute('LOCK TABLE '+POLICY+', '+OAUTH+'.credentials, '+OAUTH+'.credential_locks, '+OAUTH+'.intents, '
                            'nexus_v6_test.runs,nexus_v6_test.bookings,nexus_v6_test.leases IN SHARE ROW EXCLUSIVE MODE')
                cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v6_test.runs WHERE relay_enabled OR fence_state <> 'CLOSED') "
                            "OR EXISTS(SELECT 1 FROM nexus_v6_test.bookings WHERE state <> 'CONFIRMED') "
                            "OR EXISTS(SELECT 1 FROM nexus_v6_test.leases WHERE state <> 'RELEASED') "
                            'OR EXISTS(SELECT 1 FROM '+OAUTH+'.intents)')
                if cur.fetchone()!=(False,):raise ValueError()
                yield cur
            conn.commit()
        except Exception:
            try:conn.rollback()
            except Exception:pass
            raise
        finally:conn.close()

    def credential(self,cur):
        cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM '+OAUTH+
                    '.credentials WHERE binding_hash=%s FOR UPDATE',(self.binding,))
        return cur.fetchone()

    def policy(self,cur,*,refresh,revision=None):
        cur.execute('SELECT revision,valid_until,write_enrollment_authorized,clinic_write_consented,create_authorized,'
                    'refresh_authorized,cancel_authorized,reschedule_authorized,paused,revoked,key_id,nonce,ciphertext '
                    'FROM '+POLICY+' WHERE binding_hash=%s FOR UPDATE',(self.locator,))
        row=cur.fetchone()
        cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        if (row is None or row[2:10]!=(True,True,False,refresh,False,False,False,False)
                or now+timedelta(minutes=3)>=row[1] or revision is not None and row[0]!=revision):raise ValueError()
        data=json.loads(self.cipher.open(self.vault._storage.domain('google-write-policy-v1'),self.locator,row[10:13]))
        if any(data.get(k)!=v for k,v in self.policy_fields.items()):raise ValueError()
        if data.get('credential_ref')!=bytes(self.original[0]).hex():raise ValueError()
        return row,now

    def owned_lock(self,cur):
        cur.execute('SELECT owner_hash FROM '+OAUTH+'.credential_locks WHERE binding_hash=%s FOR UPDATE',(self.binding,))
        if cur.fetchone()!=(self.owner,):raise ValueError()

    def execute(self,*,approved=False,transport=refresh_once):
        if approved is not True or self.started:return 'V6_REFRESH_DENIED'
        self.started=True
        try:
            with self.tx() as cur:
                self.original=self.credential(cur)
                old,reference,expiry=self.vault._decode_fields(self.fields,self.original)
                policy,now=self.policy(cur,refresh=False)
                if old.get('oauth_client_id')!=self.client_id or expiry>now-timedelta(minutes=2):raise ValueError()
                self.deadline=min(policy[1]-timedelta(minutes=2),now+timedelta(minutes=2))
                cur.execute('INSERT INTO '+OAUTH+'.credential_locks(binding_hash,owner_hash) VALUES(%s,%s)',(self.binding,self.owner))
                cur.execute('UPDATE '+POLICY+' SET refresh_authorized=TRUE WHERE binding_hash=%s AND revision=%s RETURNING revision',
                            (self.locator,policy[0]))
                self.revision=cur.fetchone()[0]
                self.claim_attempted=True
            # Claim commit acknowledged. No second invocation can pass the lock.
            with self.tx() as cur:
                self.owned_lock(cur)
                current,now=self.policy(cur,refresh=True,revision=self.revision)
                if now>=self.deadline or self.credential(cur)!=self.original:raise ValueError()
                self.provider_called=True
                response=transport(old,self.client_id,self.secret)
                cur.execute('SELECT clock_timestamp()');finished=cur.fetchone()[0]
                if not now<=finished<self.deadline:raise ValueError()
                new=updated_payload(old,response,finished)
                envelope=self.cipher.seal(self.vault._storage.domain('google-write-credential-v1'),self.binding+reference,
                    json.dumps(new,sort_keys=True,separators=(',',':')).encode())
                self.expected=(*self.original[:2],*envelope)
                self.vault._decode_fields(self.fields,self.expected)
                cur.execute('DELETE FROM '+OAUTH+'.credentials WHERE binding_hash=%s RETURNING credential_ref',(self.binding,))
                if cur.fetchone()!=(reference,):raise ValueError()
                cur.execute('INSERT INTO '+OAUTH+'.credentials(binding_hash,credential_ref,enrollment_hash,key_id,nonce,ciphertext) '
                            'VALUES(%s,%s,%s,%s,%s,%s)',(self.binding,*self.expected))
                cur.execute('UPDATE '+POLICY+' SET refresh_authorized=FALSE WHERE binding_hash=%s AND revision=%s RETURNING revision',
                            (self.locator,self.revision))
                self.final_revision=cur.fetchone()[0]
            # Independent readback before releasing the owned lock.
            with self.tx() as cur:
                self.owned_lock(cur)
                self.policy(cur,refresh=False,revision=self.final_revision)
                if self.credential(cur)!=self.expected:raise ValueError()
                decoded,_,expiry=self.vault._decode_fields(self.fields,self.expected)
                if decoded!=new:raise ValueError()
                cur.execute('DELETE FROM '+OAUTH+'.credential_locks WHERE binding_hash=%s AND owner_hash=%s RETURNING binding_hash',
                            (self.binding,self.owner))
                if cur.fetchone()!=(self.binding,):raise ValueError()
            return 'V6_REFRESH_STORED_VERIFIED_NO_CREATE'
        except Exception:
            return 'V6_REFRESH_UNKNOWN_NO_RETRY_RECONCILE_LOCK' if self.claim_attempted else 'V6_REFRESH_DENIED_BEFORE_CLAIM'


def main():
    if (os.environ.get('NEXUS_V6_PRIVATE_REFRESH_APPROVED')!='YES'
            or os.environ.get('RENDER_SERVICE_ID')!='srv-dbrclc56e07s73b94ceg'):
        return 'V6_REFRESH_DISABLED'
    try:
        from .v6_private_credential_preflight import configuration
        from .v6_write_enrollment_policy_once import enrollment_payload
        from .v6_google_storage_metadata_probe import approved_dsn
        from nexus_integrado.nexus_adaptacao.google_integration_runtime import _KeyProvider
        from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
        from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
        from nexus_integrado.nexus_adaptacao.v6_google_write_connection import connect_v6_write
        b,(key,index)=configuration(os.environ)
        locator,_=enrollment_payload(os.environ)
        fields={k:b[k] for k in ('operator_id','clinic_id','calendar_id','google_account')}
        dsn=os.environ['NEXUS_CATALOG_DATABASE_URL']
        if not approved_dsn(dsn):raise ValueError()
        # Verify independent least-privilege V6 identity/ACLs first.
        connect_v6_write(os.environ['NEXUS_V6_PRIVATE_DATABASE_URL']).close()
        import psycopg
        def connect():return psycopg.connect(dsn,autocommit=False,sslmode='require',require_auth='scram-sha-256',connect_timeout=5)
        cipher=EnvelopeCipher(_KeyProvider(key))
        vault=PostgresWriteCredentialVault(connect,cipher,index_key=index,clock=lambda:datetime.now(timezone.utc),storage_profile='v6-isolated-v1')
        job=V6PrivateWriteRefreshOnce(connect=connect,vault=vault,cipher=cipher,fields=fields,locator=locator,
            policy_fields={k:b[k] for k in ('operator_id','clinic_id','calendar_id','google_account','professional_id','unit_id')},
            client_id=os.environ['NEXUS_GOOGLE_CLIENT_ID'],client_secret=os.environ['NEXUS_GOOGLE_CLIENT_SECRET'])
        return job.execute(approved=True)
    except Exception:return 'V6_REFRESH_CONFIGURATION_UNAVAILABLE'


if __name__=='__main__':print(main())
