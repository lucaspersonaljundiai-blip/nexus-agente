"""Private WRITE credential/policy metadata only; no grants, writes or Google I/O."""
import base64
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
from private_apply_test_read_policy import APPROVED_TEST_BINDING
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, _digest
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
from nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES

SERVICE='srv-dbqjc0ec6qcc73fh2mag'


def inspect(connect,cipher,index):
    stage='target'
    try:
        b=APPROVED_TEST_BINDING
        fields=dict(zip(('operator_id','clinic_id','calendar_id','google_account'),b))
        policy_fields={**fields,'professional_id':'profissional-piloto','unit_id':'unidade-piloto'}
        vault=PostgresWriteCredentialVault(connect,cipher,index_key=index,clock=lambda:datetime.now(timezone.utc))
        binding=vault._binding_fields(fields)
        locator=_digest(index,'google-write-policy-binding-v1',list(policy_fields.values()))
        with connect() as con:
            with con.cursor() as cur:
                cur.execute('SET TRANSACTION READ ONLY')
                cur.execute("SET LOCAL statement_timeout='5s'")
                cur.execute("SET LOCAL lock_timeout='1s'")
                cur.execute("SELECT current_database()='nexus_whatsapp_inbox_teste',"
                            "current_user='nexus_inbox_teste'")
                if cur.fetchone()!=(True,True):raise ValueError()
                stage='credential'
                cur.execute('SELECT c.credential_ref,c.enrollment_hash,c.key_id,c.nonce,c.ciphertext '
                    'FROM nexus_google_write_oauth_v1.credentials c WHERE c.binding_hash=%s '
                    'AND NOT EXISTS(SELECT 1 FROM nexus_google_write_oauth_v1.credential_locks l '
                    'WHERE l.binding_hash=c.binding_hash)',(binding,))
                row=cur.fetchone()
                if row is None:
                    con.rollback()
                    return {'outcome':'EXACT_WRITE_CREDENTIAL_ABSENT_OR_LOCKED','write_performed':False}
                data,reference,expiry=vault._decode_fields(fields,row)
                result={'outcome':'WRITE_METADATA_VERIFIED','binding_verified':True,
                    'credential_scopes_exact':tuple(data['granted_scopes'])==WRITE_SCOPES,
                    'access_credential_expired':expiry<=datetime.now(timezone.utc),
                    'access_credential_has_two_minutes':expiry>datetime.now(timezone.utc)+timedelta(minutes=2),
                    'refresh_credential_present':type(data['refresh_token']) is str and bool(data['refresh_token']),
                    'oauth_client_binding_present':'oauth_client_id' in data,
                    'oauth_client_matches_test_host':data.get('oauth_client_id') == '515421462722-5bu4h1jlq1qpjs2uslqvggfao4q7pv19.apps.googleusercontent.com',
                    'write_performed':False,'database_written':False}
                stage='policy'
                cur.execute('SELECT revision,valid_until>clock_timestamp(),write_enrollment_authorized,'
                    'clinic_write_consented,create_authorized,refresh_authorized,paused,revoked,'
                    'key_id,nonce,ciphertext FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s',(locator,))
                policy=cur.fetchone()
                result['exact_write_policy_present']=policy is not None
                if policy is not None:
                    payload=json.loads(cipher.open('google-write-policy-v1',locator,policy[8:11]))
                    result['write_policy_binding_verified']=(type(payload) is dict
                        and all(payload.get(k)==v for k,v in policy_fields.items())
                        and payload.get('credential_ref')==reference.hex())
                    for key,value in zip(('write_policy_current','write_enrollment_authorized',
                        'clinic_write_consented','create_authorized','refresh_authorized','paused','revoked'),policy[1:8]):
                        if type(value) is not bool:raise ValueError()
                        result[key]=value
                con.rollback()
                return result
    except Exception:
        return {'outcome':'NOT_VERIFIED','stage':stage,'write_performed':False,'database_written':False}


def main():
    try:
        if os.environ.get('RENDER_SERVICE_ID')!=SERVICE:raise ValueError()
        import psycopg
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        encryption=base64.b64decode(os.environ.pop('PILOT_BROWSER_ENCRYPTION_KEY_B64'),validate=True)
        index=base64.b64decode(os.environ.pop('PILOT_BROWSER_INDEX_KEY_B64'),validate=True)
        if len(encryption)!=32 or len(index)!=32 or encryption==index:raise ValueError()
        class Provider:
            def active(self):return 'render-v1',encryption
            def get(self,key):
                if key!='render-v1':raise ValueError()
                return encryption
        def connect():
            return psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',
                connect_timeout=5,autocommit=False,
                options='-c default_transaction_read_only=on -c statement_timeout=5000')
        result=inspect(connect,EnvelopeCipher(Provider()),index)
    except Exception:
        result={'outcome':'NOT_VERIFIED','stage':'inputs','write_performed':False,'database_written':False}
    print('WRITE_CREDENTIAL_METADATA '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['outcome']=='WRITE_METADATA_VERIFIED' else 1


if __name__=='__main__':raise SystemExit(main())
