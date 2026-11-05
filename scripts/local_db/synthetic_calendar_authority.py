"""Synthetic encrypted authority fixtures ONLY for exclusive disposable databases.
Reuses test data builders; runtime repositories, RLS, SQL and authentication are real.
Not an enrollment/approval tool; no real credentials or permissions are issued.
"""
from pathlib import Path
import sys, json
from datetime import datetime, timezone
from unittest.mock import patch
import psycopg
from psycopg import sql
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'scripts/local_db'),str(ROOT/'nexus_integrado'),str(ROOT/'nexus_integrado/tests')]
from ephemeral_local import maintenance, exclusive_name, checked_dsn
from contextlib import contextmanager
import test_operator_pilot_scope_pg as fixture
import test_family_calendar_provider_pg as clock_fixture
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from nexus_adaptacao.google_calendar_read_policy_pg import PostgresCalendarReadPolicyRepository
from nexus_adaptacao.google_oauth_pg_storage import PostgresOAuthStorage
from nexus_adaptacao.google_operator_calendar_reader import GoogleOperatorCalendarReader
from nexus_adaptacao.family_current_read_authority_pg import CurrentOperatorReadAuthority
from nexus_adaptacao.family_calendar_read_composition import OperatorSnapshotReader
from nexus_adaptacao.operator_pilot_scope_pg import OperatorPilotScopeRepository,build_scoped_current_family_provider


@contextmanager
def prepared_synthetic_authority(dsn, database, *, changes=False):
 exclusive_name(database)
 checked_dsn(dsn,database)
 if type(changes) is not bool:raise ValueError()
 now=datetime.now(timezone.utc).replace(microsecond=0)
 f=fixture.Tests('runTest')
 try:
  with patch.object(clock_fixture,'datetime',return_value=now):f.setUp()
  a=f.a; r=a.row
  if changes:
   import copy,hashlib
   from datetime import timedelta
   from nexus_adaptacao.google_approved_service_config_pg import _canonical
   data=json.loads(a.cipher.open('approved-service-config-v1',f.ch,f.approved[9:]))
   second=copy.deepcopy(data['content']['scheduling_rules']['candidates'][0])
   second['slot_id']='slot-second'
   for key in ('start','end'):
    second[key]=(datetime.fromisoformat(second[key])+timedelta(hours=2)).isoformat(timespec='microseconds')
   data['content']['scheduling_rules']['candidates'].append(second)
   digest=hashlib.sha256(_canonical(data).encode()).hexdigest()
   f.approved[4]=bytes.fromhex(digest)
   f.approved[9:]=a.cipher.seal('approved-service-config-v1',f.ch,_canonical(data).encode())
   scope_data=json.loads(a.cipher.open('operator-pilot-scope-v1',f.sh,f.scope[4:]))
   scope_data['config_digest']=digest
   f.scope[4:]=a.cipher.seal('operator-pilot-scope-v1',f.sh,_canonical(scope_data).encode())
  text=(ROOT/'scripts/local_db/authority_structure.sql').read_text()
  guard="current_database()<>'nexus_pilot_local'"
  assert text.count(guard)==1
  maintenance('BEGIN;'+text.replace(guard,"current_database()<>'"+database+"'")+'COMMIT;',database)
  inserts=[];policies=[]
  def seed(table,columns,values,scope_column,scope_value):
   schema,name=table.split('.')
   inserts.append(sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(sql.Identifier(schema,name),sql.SQL(',').join(map(sql.Identifier,columns)),sql.SQL(',').join(map(sql.Literal,values))).as_string())
   policies.extend([sql.SQL('GRANT USAGE ON SCHEMA {} TO nexus_pilot_runtime_v1').format(sql.Identifier(schema)).as_string(),sql.SQL('GRANT SELECT ON {} TO nexus_pilot_runtime_v1').format(sql.Identifier(schema,name)).as_string(),sql.SQL('CREATE POLICY fixture_binding ON {} FOR SELECT TO nexus_pilot_runtime_v1 USING ({}={})').format(sql.Identifier(schema,name),sql.Identifier(scope_column),sql.Literal(scope_value)).as_string()])
  seed('nexus_operator_v1.principals',['subject_hash','clinic_hash','active','key_id','nonce','ciphertext'],[r[0],*r[6:11]],'clinic_hash',r[6])
  seed('nexus_operator_v1.sessions',['session_hash','subject_hash','expires_at','revoked','key_id','nonce','ciphertext'],[a.sd,*r[:6]],'session_hash',a.sd)
  ph,vh,_=a.expected
  seed('nexus_calendar_policy_v1.policies',['binding_hash','revision','valid_until','read_authorized','clinic_consented','paused','revoked','key_id','nonce','ciphertext'],[ph,*r[11:20]],'binding_hash',ph)
  seed('nexus_oauth_v1.tokens',['binding_hash','key_id','nonce','ciphertext'],[vh,*r[20:23]],'binding_hash',vh)
  policies.extend(["GRANT SELECT ON nexus_oauth_v1.enrollment_locks TO nexus_pilot_runtime_v1",sql.SQL('CREATE POLICY fixture_binding ON nexus_oauth_v1.enrollment_locks FOR SELECT TO nexus_pilot_runtime_v1 USING (binding_hash={})').format(sql.Literal(vh)).as_string()])
  seed('nexus_operator_pilot_scope_v1.scopes',['binding_hash','revision','valid_until','enabled','revoked','key_id','nonce','ciphertext'],[f.sh,*f.scope],'binding_hash',f.sh)
  from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
  from nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
  from nexus_adaptacao.google_oauth_pg_storage import _digest
  preview=PostgresWriteCredentialVault(lambda:None,a.cipher,index_key=a.key,clock=lambda:now)
  enrollment='synthetic-local-enrollment'
  wb=preview._binding(a.context)
  ref=bytes.fromhex(preview.preview_credential_reference(a.context,enrollment_reference=enrollment))
  eh=_digest(a.key,'write-enrollment-metadata-v1',[enrollment])
  payload=preview._context_fields(a.context)|dict(access_token='synthetic-access-'+'a'*40,refresh_token='synthetic-refresh-'+'r'*40,expires_at=a.context.expires_at.isoformat(),granted_scopes=WRITE_SCOPES,enrollment_reference=enrollment)
  envelope=a.cipher.seal('google-write-credential-v1',wb+ref,json.dumps(payload,sort_keys=True,separators=(',',':')).encode())
  seed('nexus_google_write_oauth_v1.credentials',['binding_hash','credential_ref','enrollment_hash','key_id','nonce','ciphertext'],[wb,ref,eh,*envelope],'binding_hash',wb)
  policies.extend(['GRANT SELECT ON nexus_google_write_oauth_v1.credential_locks TO nexus_pilot_runtime_v1',sql.SQL('CREATE POLICY fixture_binding ON nexus_google_write_oauth_v1.credential_locks FOR SELECT TO nexus_pilot_runtime_v1 USING (binding_hash={})').format(sql.Literal(wb)).as_string()])
  policy_payload=json.loads(a.cipher.open('google-write-policy-v1',f.wh,f.write[8:]))
  policy_payload['credential_ref']=ref.hex()
  f.write[8:]=a.cipher.seal('google-write-policy-v1',f.wh,json.dumps(policy_payload,sort_keys=True,separators=(',',':')).encode())
  seed('nexus_google_write_policy_v1.policies',['binding_hash','revision','valid_until','write_enrollment_authorized','clinic_write_consented','create_authorized','refresh_authorized','paused','revoked','key_id','nonce','ciphertext'],[f.wh,*f.write],'binding_hash',f.wh)
  ap=f.approved
  seed('nexus_approved_service_config_v1.revisions',['binding_hash','revision','source_ref','config_digest','valid_from','valid_until','approved_at','supersedes_revision','key_id','nonce','ciphertext'],[f.ch,ap[3],ap[0],*ap[4:]],'binding_hash',f.ch)
  seed('nexus_approved_service_config_v1.heads',['binding_hash','source_ref','revision','updated_at','revoked_at','revocation_ref'],[f.ch,ap[0],ap[3],ap[7],None,None],'binding_hash',f.ch)
  maintenance('BEGIN;'+ ';'.join(inserts+policies)+';COMMIT;',database)
  if changes:maintenance('UPDATE nexus_google_write_policy_v1.policies SET cancel_authorized=true,reschedule_authorized=true;',database)
  # A foreign opaque binding canary must remain invisible to the runtime.
  foreign=bytes([f.sh[0]^255])+f.sh[1:]
  maintenance(sql.SQL('INSERT INTO nexus_operator_pilot_scope_v1.scopes (binding_hash,revision,valid_until,enabled,revoked,key_id,nonce,ciphertext) SELECT {},revision,valid_until,enabled,revoked,key_id,nonce,ciphertext FROM nexus_operator_pilot_scope_v1.scopes WHERE binding_hash={}').format(sql.Literal(foreign),sql.Literal(f.sh)).as_string(),database)
  assert maintenance('SELECT count(*) FROM nexus_operator_pilot_scope_v1.scopes;',database)=='2'

  assert a.key==b'i'*32
  yield dict(environ=dict(a.env),binding=list(a.binding))
 finally:
  f.doCleanups()


def mount_synthetic_authority(dsn,database,material):
 """Build fresh process-local objects from the already seeded synthetic custody.

 Only fixed test keys/cookie/binding are accepted. No real custody is restored.
 DSN stays in memory; children receive it through multiprocessing's private IPC.
 """
 exclusive_name(database);checked_dsn(dsn,database)
 expected=dict(environ={'wsgi.url_scheme':'https','HTTP_HOST':'fixture.invalid',
  'HTTP_COOKIE':'__Host-nexus_operator_session='+'s'*43},
  binding=['operator','nexus-piloto','test@example.invalid','subject','professional','unit'])
 if type(material) is not dict or material!=expected:raise ValueError('Synthetic material required')
 from test_family_current_read_authority_pg import Keys
 from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
 from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
 cipher=EnvelopeCipher(Keys());index_key=b'i'*32
 clock=lambda:datetime.now(timezone.utc)
 def connect():return psycopg.connect(dsn,connect_timeout=5,options='-c statement_timeout=10000 -c lock_timeout=3000')
 store=PostgresOperatorLoginStore(connect,cipher,index_key=index_key)
 resolver=GoogleOAuthOperatorSessionResolver(origin='https://fixture.invalid',load_session_by_digest=store.load_session_by_digest,clock=clock)
 policy=PostgresCalendarReadPolicyRepository(connect,cipher,index_key=index_key,clock=clock)
 vault=PostgresOAuthStorage(connect,cipher,index_key=index_key,clock=clock,identity_profile_enabled=True)
 calls=[]
 def page(url,headers):calls.append('READ');return {'items':[]}
 reader=GoogleOperatorCalendarReader(resolve_operator=resolver,load_read_policy=policy.load_read_policy,load_credential=vault.load_read_credential,page_loader=page,clock=clock,enabled=True)
 authority=CurrentOperatorReadAuthority(reader=reader,environ=material['environ'],binding=tuple(material['binding']),connect=connect,cipher=cipher,index_key=index_key,clock=clock,enabled=True)
 snapshot=OperatorSnapshotReader(reader=reader,environ=material['environ'],binding=tuple(material['binding']),enabled=True)
 scope=OperatorPilotScopeRepository(authority=authority,service_id='service',clock=clock,enabled=True)
 provider=build_scoped_current_family_provider(scope_repository=scope,snapshot_reader=snapshot,enabled=True)
 from nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
 writepolicies=PostgresWritePolicyRepository(connect,cipher,index_key=index_key,clock=clock)
 writevault=PostgresWriteCredentialVault(connect,cipher,index_key=index_key,clock=clock)
 return provider,calls,connect,snapshot,writepolicies,writevault


@contextmanager
def synthetic_authority(dsn,database,*,changes=False):
 """Compatibility wrapper for the existing single-process rehearsals."""
 with prepared_synthetic_authority(dsn,database,changes=changes) as material:
  yield mount_synthetic_authority(dsn,database,material)
