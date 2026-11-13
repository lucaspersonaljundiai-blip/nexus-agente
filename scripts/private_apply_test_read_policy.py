# Standalone reviewed source composition. No external package beyond psycopg/cryptography.
# Cipher functions copied verbatim from LIVE04ca55fb; no application imports.
import os,json,hmac,base64,getpass,sys,warnings
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")

def _digest(key, purpose, value):
    return hmac.digest(key, _json(["nexus-oauth-index-v1", purpose, value]), "sha256")

class EnvelopeCipher:
    """Standard AES-256-GCM, random 96-bit nonce and context-bound AAD.

    Provider has active()->(key_id, bytes), get(key_id)->bytes. Provider must
    enforce key custody/lifecycle/usage limits and reject unknown/retired keys.
    No production key or provider is configured here; rotation is NOT automatic.
    """
    def __init__(self, provider):
        if not callable(getattr(provider, "active", None)) or not callable(getattr(provider, "get", None)):
            raise ValueError("Explicit key provider required")
        self._provider = provider

    @staticmethod
    def _key(key_id, key):
        if (type(key_id) is not str or not key_id.isascii() or
                not 1 <= len(key_id) <= 128 or type(key) is not bytes or len(key) != 32):
            raise ValueError("Invalid encryption configuration")
        return key

    def seal(self, purpose, locator, plaintext):
        try:
            key_id, key = self._provider.active()
            aes = AESGCM(self._key(key_id, key))
            nonce = os.urandom(12)
            aad = _json(["nexus-oauth-v1", purpose, locator.hex(), key_id])
            return key_id, nonce, aes.encrypt(nonce, plaintext, aad)
        except Exception:
            raise RuntimeError("Encryption unavailable") from None

    def open(self, purpose, locator, envelope):
        try:
            key_id, nonce, ciphertext = envelope
            key = self._key(key_id, self._provider.get(key_id))
            aad = _json(["nexus-oauth-v1", purpose, locator.hex(), key_id])
            return AESGCM(key).decrypt(bytes(nonce), bytes(ciphertext), aad)
        except Exception:
            raise RuntimeError("Encrypted record unavailable") from None

    def __repr__(self):
        return "EnvelopeCipher(<injected provider>)"
APPROVED_TEST_BINDING=('nexus-piloto-admin','nexus-piloto','8f76086ae1974753d6c94bf59ecabca654c39f3196b64e194dd9740afe7ceda1@group.calendar.google.com','102493884890830083793')
"""Prepared private test-only policy executor; no CLI, env discovery, or grants.
Trusted caller must obtain specific approval before apply=True. No live use yet.
"""
import hmac,json



class PolicyPreparationRejected(PermissionError):pass

def prepare_policy(*,connect,cipher,index_key,approved_binding,expected_admin_role,apply=False):
 """Inspect protected binding, optionally INSERT one finite policy, never upsert.
 Does not return payloads, locators, timestamps, keys or identities. The final
 Boolean records an acknowledged COMMIT, not independent runtime verification.
 A commit exception is UNKNOWN; never retry automatically.
 """
 if (type(apply) is not bool or not callable(connect) or type(cipher) is not EnvelopeCipher
     or type(index_key) is not bytes or len(index_key)!=32 or type(approved_binding) is not tuple
     or len(approved_binding)!=4 or any(type(x) is not str or not x or len(x)>512 for x in approved_binding)):
  raise PolicyPreparationRejected('Invalid approved dependencies')
 if (approved_binding != APPROVED_TEST_BINDING or type(expected_admin_role) is not str
     or not expected_admin_role or len(expected_admin_role)>63 or expected_admin_role=='nexus_pilot_runtime_v1'
     or any(not (c.isalnum() or c=='_') for c in expected_admin_role)):
  raise PolicyPreparationRejected('Exact approved binding and administrator required')
 operator,clinic,calendar,subject=approved_binding
 if (operator!='nexus-piloto-admin' or clinic!='nexus-piloto' or '@group.calendar.google.com' not in calendar
     or any(ord(c)<33 or ord(c)>126 for x in approved_binding for c in x)):
  raise PolicyPreparationRejected('Invalid approved test binding')
 subject_hash=hmac.digest(index_key,_json(['nexus-operator-index-v1','subject',['https://accounts.google.com',subject]]),'sha256')
 token_hash=_digest(index_key,'binding',[clinic,calendar,subject])
 policy_hash=_digest(index_key,'calendar-read-policy-binding',list(approved_binding))
 con=cur=None;commit_started=False
 try:
  con=connect()
  if con.autocommit is not False:raise ValueError()
  cur=con.cursor()
  if not apply:cur.execute('SET TRANSACTION READ ONLY')
  cur.execute("SET LOCAL statement_timeout='10s'")
  cur.execute("SET LOCAL lock_timeout='2s'")
  cur.execute("SET LOCAL idle_in_transaction_session_timeout='15s'")
  cur.execute("SELECT current_database()='nexus_whatsapp_inbox_teste',current_user=%s",(expected_admin_role,))
  if cur.fetchone()!=(True,True):raise ValueError()
  # Ordinary SELECT for inspection; serialize principal revocation with INSERT.
  cur.execute('SELECT active,key_id,nonce,ciphertext FROM nexus_operator_v1.principals WHERE subject_hash=%s'+(' FOR SHARE' if apply else ''),(subject_hash,))
  row=cur.fetchone()
  if row is None or row[0] is not True:raise ValueError()
  principal=json.loads(cipher.open('operator-principal',subject_hash,row[1:]))
  expected={'issuer':'https://accounts.google.com','subject':subject,'operator_id':operator,'clinic_id':clinic,'calendar_id':calendar,'google_link_authorized':True}
  if type(principal) is not dict or principal.get('google_link_authorized') is not True or principal!=expected:raise ValueError()
  if apply:
   # SHARE blocks concurrent token/lock INSERT/UPDATE/DELETE until COMMIT.
   # Bounded by lock_timeout; denial never relaxes locking or auto-retries.
   cur.execute('LOCK TABLE nexus_oauth_v1.tokens,nexus_oauth_v1.enrollment_locks IN SHARE MODE')
  cur.execute('SELECT (SELECT count(*)=1 FROM nexus_oauth_v1.tokens),EXISTS(SELECT 1 FROM nexus_oauth_v1.tokens WHERE binding_hash=%s),NOT EXISTS(SELECT 1 FROM nexus_oauth_v1.enrollment_locks)',(token_hash,))
  if cur.fetchone()!=(True,True,True):raise ValueError()
  cur.execute("SELECT to_regclass('nexus_calendar_policy_v1.policies') IS NOT NULL")
  exists=cur.fetchone()
  if exists not in ((True,),(False,)):raise ValueError()
  if exists==(True,):
   cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s)',(policy_hash,))
   if cur.fetchone()!=(True,):raise ValueError()
  elif apply:raise ValueError()
  if apply:
   cur.execute("SELECT nspowner=(SELECT oid FROM pg_roles WHERE rolname=current_user) FROM pg_namespace WHERE nspname='nexus_calendar_policy_v1'")
   if cur.fetchone()!=(True,):raise ValueError()
   cur.execute("SELECT c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user),s.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user),p.proowner=(SELECT oid FROM pg_roles WHERE rolname=current_user),t.tgenabled IN ('O','A') FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_class s ON s.relnamespace=n.oid AND s.relname='revision_seq' AND s.relkind='S' JOIN pg_trigger t ON t.tgrelid=c.oid AND t.tgname='policy_revision' AND NOT t.tgisinternal JOIN pg_proc p ON p.oid=t.tgfoid AND p.proname='bump_revision' AND p.pronamespace=n.oid WHERE n.nspname='nexus_calendar_policy_v1' AND c.relname='policies' AND c.relkind='r'")
   if cur.fetchone()!=(True,True,True,True):raise ValueError()
  if not apply:
   con.rollback();return {'binding_verified':True,'policy_inserted':False,'read_performed':False}
  payload=dict(operator_id=operator,clinic_id=clinic,calendar_id=calendar,google_account=subject,professional_id='profissional-piloto',unit_id='unidade-piloto',calendar_timezone='America/Sao_Paulo')
  envelope=cipher.seal('calendar-read-policy',policy_hash,_json(payload))
  cur.execute("INSERT INTO nexus_calendar_policy_v1.policies (binding_hash,revision,valid_until,read_authorized,clinic_consented,paused,revoked,key_id,nonce,ciphertext) VALUES (%s,1,clock_timestamp()+interval '2 hours',TRUE,TRUE,FALSE,FALSE,%s,%s,%s) ON CONFLICT (binding_hash) DO NOTHING RETURNING revision>0,valid_until>clock_timestamp() AND valid_until<=clock_timestamp()+interval '2 hours',read_authorized,clinic_consented,NOT paused,NOT revoked",(policy_hash,*envelope))
  if cur.fetchone()!=(True,True,True,True,True,True):raise ValueError()
  commit_started=True;con.commit()
  return {'binding_verified':True,'policy_inserted':True,'read_performed':False}
 except Exception:
  if con is not None:
   try:con.rollback()
   except Exception:pass
  raise PolicyPreparationRejected('Policy commit outcome unknown; reconcile privately' if commit_started else 'Policy preparation rejected') from None
 finally:
  for obj in (cur,con):
   if obj is not None:
    try:obj.close()
    except Exception:pass

SCHEMA_SQL="-- PREPARED ONLY. Requires explicit approval before application.\n-- Run once through an approved private admin session in the test DB only.\n-- No secrets, policy rows or OAuth rows are created here.\nBEGIN;\nSET LOCAL lock_timeout='2s';\nSET LOCAL statement_timeout='10s';\nDO $$ BEGIN\n IF current_database() <> 'nexus_whatsapp_inbox_teste' THEN\n  RAISE EXCEPTION 'Wrong database';\n END IF;\n IF current_user='nexus_pilot_runtime_v1' THEN\n  RAISE EXCEPTION 'Runtime cannot own policy schema';\n END IF;\n IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname='nexus_calendar_policy_v1') THEN\n  RAISE EXCEPTION 'Existing schema requires inspection, not replacement';\n END IF;\nEND $$;\n\nCREATE SCHEMA nexus_calendar_policy_v1;\nCREATE SEQUENCE nexus_calendar_policy_v1.revision_seq AS BIGINT NO CYCLE;\nCREATE TABLE nexus_calendar_policy_v1.policies (\n binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),\n revision BIGINT NOT NULL CHECK (revision > 0),\n valid_until TIMESTAMPTZ NOT NULL,\n read_authorized BOOLEAN NOT NULL DEFAULT FALSE,\n clinic_consented BOOLEAN NOT NULL DEFAULT FALSE,\n paused BOOLEAN NOT NULL DEFAULT TRUE,\n revoked BOOLEAN NOT NULL DEFAULT TRUE,\n key_id TEXT NOT NULL,\n nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),\n ciphertext BYTEA NOT NULL\n);\nCREATE FUNCTION nexus_calendar_policy_v1.bump_revision() RETURNS trigger\n LANGUAGE plpgsql SET search_path = pg_catalog AS $$\nBEGIN\n NEW.revision := nextval('nexus_calendar_policy_v1.revision_seq'::regclass);\n RETURN NEW;\nEND;\n$$;\nCREATE TRIGGER policy_revision BEFORE INSERT OR UPDATE\n ON nexus_calendar_policy_v1.policies FOR EACH ROW\n EXECUTE FUNCTION nexus_calendar_policy_v1.bump_revision();\n\nREVOKE ALL ON SCHEMA nexus_calendar_policy_v1 FROM PUBLIC;\nREVOKE ALL ON ALL TABLES IN SCHEMA nexus_calendar_policy_v1 FROM PUBLIC;\nREVOKE ALL ON ALL SEQUENCES IN SCHEMA nexus_calendar_policy_v1 FROM PUBLIC;\nREVOKE ALL ON ALL FUNCTIONS IN SCHEMA nexus_calendar_policy_v1 FROM PUBLIC;\n-- This stage intentionally grants runtime nothing and creates no policy.\nCOMMIT;\n"
ACL_SQL="-- PREPARED ONLY. Separate action-time security approval required.\n-- New runtime access covers encrypted READ credential/policy fields only.\nBEGIN;\nSET LOCAL lock_timeout='2s';\nSET LOCAL statement_timeout='10s';\nDO $$ BEGIN\n IF current_database() <> 'nexus_whatsapp_inbox_teste' THEN\n  RAISE EXCEPTION 'Wrong database';\n END IF;\n IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1') THEN\n  RAISE EXCEPTION 'Expected restricted runtime absent';\n END IF;\n IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname='nexus_calendar_policy_v1'\n   AND nspowner=(SELECT oid FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1')) THEN\n  RAISE EXCEPTION 'Runtime must not own policy schema';\n END IF;\nEND $$;\nGRANT USAGE ON SCHEMA nexus_calendar_policy_v1 TO nexus_pilot_runtime_v1;\nGRANT SELECT (binding_hash,revision,valid_until,read_authorized,clinic_consented,\n paused,revoked,key_id,nonce,ciphertext)\n ON nexus_calendar_policy_v1.policies TO nexus_pilot_runtime_v1;\n-- binding_hash and enrollment_locks.binding_hash already have SELECT;\n-- preserve those existing grants and add only the absent token fields.\nGRANT SELECT (key_id,nonce,ciphertext) ON nexus_oauth_v1.tokens TO nexus_pilot_runtime_v1;\nCOMMIT;\n"

def execute_script_confirmed(con,sql):
 cursor=con.execute(sql)
 last=cursor.statusmessage
 while cursor.nextset():last=cursor.statusmessage
 if last!='COMMIT' or int(con.info.transaction_status)!=0:
  raise RuntimeError('Transaction completion not confirmed')

def verify_runtime_negatives(con):
 role='nexus_pilot_runtime_v1'
 row=con.execute("SELECT NOT rolsuper,NOT rolbypassrls,NOT rolcreaterole,NOT rolcreatedb,NOT EXISTS(SELECT 1 FROM pg_auth_members WHERE member=r.oid) FROM pg_roles r WHERE rolname=%s",(role,)).fetchone()
 if row!=(True,True,True,True,True):raise ValueError()
 for schema in ['nexus_calendar_policy_v1','nexus_oauth_v1']:
  if con.execute("SELECT has_schema_privilege(%s,%s,'USAGE'),NOT has_schema_privilege(%s,%s,'CREATE'),NOT has_schema_privilege(%s,%s,'USAGE WITH GRANT OPTION'),nspowner<>(SELECT oid FROM pg_roles WHERE rolname=%s) FROM pg_namespace WHERE nspname=%s",(role,schema,role,schema,role,schema,role,schema)).fetchone()!=(True,True,True,True):raise ValueError()
 for table in ['nexus_calendar_policy_v1.policies','nexus_oauth_v1.tokens']:
  if con.execute("SELECT relowner<>(SELECT oid FROM pg_roles WHERE rolname=%s) FROM pg_class WHERE oid=%s::regclass",(role,table)).fetchone()!=(True,):raise ValueError()
  forbidden=['UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']
  if table.endswith('.policies'):forbidden.append('INSERT')
  for privilege in forbidden:
   if con.execute('SELECT NOT has_table_privilege(%s,%s,%s)',(role,table,privilege)).fetchone()!=(True,):raise ValueError()
  columns=con.execute('SELECT attname FROM pg_attribute WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped',(table,)).fetchall()
  for (column,) in columns:
   privileges=['UPDATE','REFERENCES','SELECT WITH GRANT OPTION']
   if table.endswith('.policies'):privileges.append('INSERT')
   for privilege in privileges:
    if con.execute('SELECT NOT has_column_privilege(%s,%s,%s,%s)',(role,table,column,privilege)).fetchone()!=(True,):raise ValueError()
 for privilege in ['USAGE','SELECT','UPDATE']:
  if con.execute("SELECT NOT has_sequence_privilege(%s,'nexus_calendar_policy_v1.revision_seq',%s)",(role,privilege)).fetchone()!=(True,):raise ValueError()
 if con.execute("SELECT NOT has_function_privilege(%s,'nexus_calendar_policy_v1.bump_revision()','EXECUTE')",(role,)).fetchone()!=(True,):raise ValueError()

def main():
 if sys.argv[1:]!=['--apply-approved-read-only-pilot'] or not sys.stdin.isatty() or not sys.stderr.isatty():
  print('Explicit approved interactive application required');return 2
 warnings.simplefilter('error',getpass.GetPassWarning)
 stage='inputs'
 try:
  import psycopg
  dsn=getpass.getpass('Approved private test admin DSN (hidden): ')
  index=base64.b64decode(getpass.getpass('Existing index key base64 (hidden): '),validate=True)
  encryption=base64.b64decode(getpass.getpass('Existing encryption key base64 (hidden): '),validate=True)
  if len(index)!=32 or len(encryption)!=32:raise ValueError()
  class Provider:
   def active(self):return 'render-v1',encryption
   def get(self,key_id):
    if key_id!='render-v1':raise ValueError()
    return encryption
  cipher=EnvelopeCipher(Provider())
  def connect():return psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',connect_timeout=5,autocommit=False)
  stage='binding_inspection'
  result=prepare_policy(connect=connect,cipher=cipher,index_key=index,approved_binding=APPROVED_TEST_BINDING,expected_admin_role='nexus_inbox_teste',apply=False)
  if result!={'binding_verified':True,'policy_inserted':False,'read_performed':False}:raise ValueError()
  print(json.dumps({'binding_verified':True}))
  stage='schema'
  with connect() as con:
   execute_script_confirmed(con,SCHEMA_SQL)
  print(json.dumps({'schema_committed':True}))
  stage='policy'
  result=prepare_policy(connect=connect,cipher=cipher,index_key=index,approved_binding=APPROVED_TEST_BINDING,expected_admin_role='nexus_inbox_teste',apply=True)
  if result.get('policy_inserted') is not True:raise ValueError()
  print(json.dumps({'policy_commit_acknowledged':True}))
  stage='acl'
  with connect() as con:execute_script_confirmed(con,ACL_SQL)
  print(json.dumps({'acl_committed':True}))
  stage='independent_readback'
  binding=APPROVED_TEST_BINDING
  locator=_digest(index,'calendar-read-policy-binding',list(binding))
  with connect() as con:
   con.execute('SET TRANSACTION READ ONLY')
   con.execute("SET LOCAL statement_timeout='5s'")
   row=con.execute('SELECT valid_until,read_authorized,clinic_consented,paused,revoked,key_id,nonce,ciphertext,clock_timestamp() FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s',(locator,)).fetchone()
   if row is None or row[1:5]!=(True,True,False,False) or not row[8]<row[0]<=row[8]+__import__('datetime').timedelta(hours=2):raise ValueError()
   expected=dict(operator_id=binding[0],clinic_id=binding[1],calendar_id=binding[2],google_account=binding[3],professional_id='profissional-piloto',unit_id='unidade-piloto',calendar_timezone='America/Sao_Paulo')
   if json.loads(cipher.open('calendar-read-policy',locator,row[5:8]))!=expected:raise ValueError()
   for table,columns in [('nexus_oauth_v1.tokens',['binding_hash','key_id','nonce','ciphertext']),('nexus_oauth_v1.enrollment_locks',['binding_hash']),('nexus_calendar_policy_v1.policies',['binding_hash','revision','valid_until','read_authorized','clinic_consented','paused','revoked','key_id','nonce','ciphertext'])]:
    for column in columns:
     if con.execute("SELECT has_column_privilege('nexus_pilot_runtime_v1',%s,%s,'SELECT')",(table,column)).fetchone()!=(True,):raise ValueError()
   verify_runtime_negatives(con)
   print(json.dumps({'runtime_negative_acl_verified':True,'policy_binding_verified':True,'runtime_read_columns_verified':True,'policy_expires_at':row[0].isoformat(),'calendar_read_performed':False}))
  return 0
 except Exception:
  print(json.dumps({'stage':stage,'outcome':'not_confirmed_reconcile_before_retry'}));return 1
if __name__=='__main__':raise SystemExit(main())
