"""PENDING AUTHORIZATION. Not runnable until reviewed approval constants are sealed.
No policy or key access from import. Do not auto-fill authorization from env/argv.
"""
import base64,getpass,hashlib,json,pathlib,sys,warnings
from datetime import datetime,timezone,timedelta

ADMIN_SHA='4b1d106f2e772242d972fcd74e106f117790abe3562fcd624dc8a2bd5e30398f'
# Must be replaced ONLY after actual explicit enrollment/ACL/key-custody approval,
# then rehashed/reviewed. Schema-install approval is not this approval.
APPROVAL_REFERENCE=None
VALID_UNTIL_ISO=None
EXPECTED_APPROVAL_DIGEST=None
ENROLLMENT_REFERENCE=None
VERIFIED_HOST_KEY_ID=None
BINDING=None
DATABASE=None
OWNER=None
SERVER=None
PORT=None
PHASE='PRECOMMIT'

def require(ok):
    if not ok:raise PermissionError('Pending or mismatched approval')

def sealed_approval():
    require(type(BINDING) is dict and set(BINDING)=={'operator_id','clinic_id','calendar_id','google_account','professional_id','unit_id'})
    require(all(type(v) is str and v for v in (DATABASE,OWNER,SERVER)) and type(PORT) is int and PORT==5432)
    require(all(type(v) is str and bool(v) for v in (APPROVAL_REFERENCE,VALID_UNTIL_ISO,EXPECTED_APPROVAL_DIGEST,ENROLLMENT_REFERENCE,VERIFIED_HOST_KEY_ID)))
    require(len(EXPECTED_APPROVAL_DIGEST)==64)
    deadline=datetime.fromisoformat(VALID_UNTIL_ISO)
    require(deadline.tzinfo is not None and datetime.now(timezone.utc)<deadline<=datetime.now(timezone.utc)+timedelta(hours=2))
    return deadline

class ExistingHostKey:
    def __init__(self,key):self.key=key
    def active(self):return VERIFIED_HOST_KEY_ID,self.key
    def get(self,key_id):
        require(type(VERIFIED_HOST_KEY_ID) is str and key_id==VERIFIED_HOST_KEY_ID);return self.key

def verify_policy_readonly(conn,cipher,index,deadline):
    from admin_enrollment_policy_once import payload
    target=conn.execute("SELECT current_database(),current_user,session_user,host(inet_server_addr()),inet_server_port(),pg_get_userbyid(datdba),current_setting('server_version_num')::int FROM pg_database WHERE datname=current_database()").fetchone()
    require(target[:6]==(DATABASE,OWNER,OWNER,SERVER,PORT,OWNER) and 180000<=target[6]<190000)
    locator,expected_envelope,credential_ref=payload(approved_binding=BINDING,
        enrollment_reference=ENROLLMENT_REFERENCE,approval_reference=APPROVAL_REFERENCE,
        index_key=index,cipher=cipher)
    expected_plaintext=json.loads(cipher.open('google-write-policy-v1',locator,expected_envelope))
    row=conn.execute('SELECT revision,valid_until,write_enrollment_authorized,clinic_write_consented,create_authorized,refresh_authorized,paused,revoked,key_id,nonce,ciphertext FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s',(locator,)).fetchone()
    require(row is not None and type(row[0]) is int and row[0]>0)
    require(row[1:8]==(deadline,True,True,False,False,False,False))
    require(row[8]==VERIFIED_HOST_KEY_ID)
    actual_plaintext=json.loads(cipher.open('google-write-policy-v1',locator,row[8:11]))
    require(actual_plaintext==expected_plaintext and actual_plaintext['credential_ref']==credential_ref)
    require(conn.execute('SELECT count(*) FROM nexus_google_write_policy_v1.policies').fetchone()==(1,))
    require(conn.execute('SELECT count(*) FROM nexus_google_write_oauth_v1.credentials').fetchone()==(0,))
    require(conn.execute('SELECT clock_timestamp()').fetchone()[0]<deadline)

def main():
    global PHASE
    deadline=sealed_approval() # fail before prompts, imports, connections
    root=pathlib.Path(__file__).resolve().parent
    require(hashlib.sha256((root/'admin_enrollment_policy_once.py').read_bytes()).hexdigest()==ADMIN_SHA)
    from admin_enrollment_policy_once import apply_once,approval_digest,payload
    require(approval_digest(BINDING,ENROLLMENT_REFERENCE,APPROVAL_REFERENCE,deadline)==EXPECTED_APPROVAL_DIGEST)
    import psycopg
    from psycopg.pq import TransactionStatus
    from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
    require(sys.stdin.isatty())
    warnings.simplefilter('error',getpass.GetPassWarning)
    # Same existing host keys only, authorized transient memory custody. Never new keys.
    encryption=base64.b64decode(getpass.getpass('Existing host encryption key (hidden): '),validate=True)
    index=base64.b64decode(getpass.getpass('Existing host index key (hidden): '),validate=True)
    require(len(encryption)==32 and len(index)==32 and encryption!=index)
    dsn=getpass.getpass('Approved test-admin DSN (hidden): ')
    cipher=EnvelopeCipher(ExistingHostKey(encryption))
    with psycopg.connect(dsn,autocommit=True,connect_timeout=10,sslmode='require',require_auth='scram-sha-256') as conn:
        result=apply_once(conn,approved_binding=BINDING,enrollment_reference=ENROLLMENT_REFERENCE,
          expected_approval_digest=EXPECTED_APPROVAL_DIGEST,approval_reference=APPROVAL_REFERENCE,
          index_key=index,cipher=cipher,expected_database=DATABASE,expected_owner=OWNER,
          expected_server=SERVER,expected_port=PORT,valid_until=deadline,
          confirmed=True,prerequisites_ready=True)
        PHASE='COMMIT_RETURNED'
        require(conn.info.transaction_status==TransactionStatus.IDLE)
        print(json.dumps({'phase':PHASE,'result':result}),flush=True)
    # Do not claim verification from the write acknowledgement alone.
    with psycopg.connect(dsn,autocommit=True,connect_timeout=10,sslmode='require',require_auth='scram-sha-256') as conn:
        with conn.transaction():
            conn.execute('SET TRANSACTION READ ONLY');conn.execute('SET LOCAL search_path=pg_catalog,public')
            conn.execute("SET LOCAL statement_timeout='20s'")
            verify_policy_readonly(conn,cipher,index,deadline)
    PHASE='POSTCHECK_OK';print(json.dumps({'phase':PHASE,'enrollment_policy_only':True,'external_calls':False,'verification_role':'admin','browser_session_verified':False,'runtime_role_verified':False}),flush=True)
    # Process ends immediately; Python cannot promise memory zeroization.

if __name__=='__main__':
    try:main()
    except Exception as exc:
        print(json.dumps({'phase':'POSTCHECK_FAILED' if PHASE=='COMMIT_RETURNED' else 'STOP_VERIFY_BEFORE_RETRY','error_type':type(exc).__name__}),flush=True)
        sys.exit(1)
