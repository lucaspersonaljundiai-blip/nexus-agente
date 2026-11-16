"""Private read-only metadata inspection. Never emits credentials or identity."""
import base64
from datetime import datetime, timezone
import json
import os
from private_apply_test_read_policy import APPROVED_TEST_BINDING, EnvelopeCipher, _digest

def inspect(connect,cipher,index):
    stage='database'
    try:
        with connect() as con:
            with con.cursor() as cur:
                cur.execute('SET TRANSACTION READ ONLY')
                cur.execute("SET LOCAL statement_timeout='5s'")
                cur.execute("SET LOCAL lock_timeout='1s'")
                cur.execute("SELECT current_database()='nexus_whatsapp_inbox_teste',current_user='nexus_inbox_teste'")
                if cur.fetchone()!=(True,True): raise ValueError()
                binding=APPROVED_TEST_BINDING
                locator=_digest(index,'binding',list(binding[1:]))
                stage='credential_lookup'
                cur.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s',(locator,))
                row=cur.fetchone()
                if row is None:
                    con.rollback();return {'outcome':'CREDENTIAL_ABSENT','read_performed':False}
                stage='credential_envelope'
                data=json.loads(cipher.open('tokens',locator,row))
                required={'clinic_id','calendar_id','google_account','access_token','refresh_token','expires_at','granted_scopes'}
                if (type(data) is not dict or set(data)!=required
                    or tuple(data[k] for k in ('clinic_id','calendar_id','google_account'))!=binding[1:]):raise ValueError()
                expiry=datetime.fromisoformat(data['expires_at'])
                if expiry.tzinfo is None:raise ValueError()
                stage='refresh_fence_structure'
                cur.execute("SELECT to_regclass('nexus_pilot_refresh_v1.fences') IS NOT NULL,"
                            "to_regclass('nexus_pilot_refresh_v1.operations') IS NOT NULL")
                structures=cur.fetchone()
                result={'outcome':'CREDENTIAL_METADATA_VERIFIED','binding_verified':True,
                        'access_credential_expired':expiry<=datetime.now(timezone.utc),
                        'refresh_credential_present':type(data['refresh_token']) is str and bool(data['refresh_token']),
                        'exact_read_scopes':data['granted_scopes']==['https://www.googleapis.com/auth/calendar.events.readonly','openid'],
                        'refresh_fences_present':structures[0] is True,'refresh_operations_present':structures[1] is True,
                        'read_performed':False}
                con.rollback();return result
    except Exception:
        return {'outcome':'NOT_VERIFIED','stage':stage,'read_performed':False}

def main():
    try:
        import psycopg
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        encryption=base64.b64decode(os.environ.pop('PILOT_BROWSER_ENCRYPTION_KEY_B64'),validate=True)
        index=base64.b64decode(os.environ.pop('PILOT_BROWSER_INDEX_KEY_B64'),validate=True)
        if len(encryption)!=32 or len(index)!=32:raise ValueError()
        class Provider:
            def active(self):return 'render-v1',encryption
            def get(self,key):
                if key!='render-v1':raise ValueError()
                return encryption
        def connect():return psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',connect_timeout=5,autocommit=False,
                                             options='-c default_transaction_read_only=on -c statement_timeout=5000')
        result=inspect(connect,EnvelopeCipher(Provider()),index)
    except Exception:result={'outcome':'NOT_VERIFIED','stage':'inputs','read_performed':False}
    print('READ_CREDENTIAL_INSPECTION '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['outcome']=='CREDENTIAL_METADATA_VERIFIED' else 1

if __name__=='__main__':raise SystemExit(main())
