"""Disposable test process ONLY. No reset, operational CLI, or real provider."""
import json,os,sys,hashlib
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest.mock import patch

def main():
 if os.environ.get('NEXUS_RESTRICTED_TRANSITION_PG')!='local-disposable-source62-to199-only':raise PermissionError('Fixture opt-in required')
 payload=json.load(sys.stdin);root=Path(payload['candidate_root']);fixture=Path(payload['fixture_root'])
 if not root.is_absolute() or not fixture.is_absolute():raise PermissionError('Absolute pinned roots required')
 manifest=json.loads((root/'tools/maintain_cycle_validation/candidate-source-map.json').read_text())
 actual={}
 for prefix,folder in [('private','private_maintenance'),('runtime','nexus_integrado/nexus_adaptacao')]:
  for p in (root/folder).rglob('*.py'):
   if not p.name.startswith('test_') and '__pycache__' not in p.parts:actual[prefix+'/'+p.relative_to(root/folder).as_posix()]=hashlib.sha256(p.read_bytes()).hexdigest()
 expected='b0bae7bf1c7777c7dfbe04d8a1bfc77d1e40f60112a2eefd85d4865810d8dee9'
 if actual!=manifest['source_map'] or hashlib.sha256(json.dumps(actual,sort_keys=True,separators=(',',':')).encode()).hexdigest()!=expected:raise PermissionError('Candidate mismatch')
 sys.path[:0]=[str(root/'private_maintenance'),str(root/'private_maintenance/supplied'),str(root/'nexus_integrado')]
 import psycopg
 from psycopg.conninfo import conninfo_to_dict,make_conninfo
 original=psycopg.connect
 uri='postgresql://fixture_private_owner:fixture-local-only@127.0.0.1:55449/nexus_test'
 def guarded(value='',**kwargs):
  p=conninfo_to_dict(make_conninfo(value,**kwargs))
  if p.get('host')!='127.0.0.1' or p.get('port')!='55449' or p.get('dbname')!='nexus_test' or p.get('user')!='fixture_private_owner' or p.get('service') or p.get('hostaddr') not in (None,'127.0.0.1'):raise PermissionError('Local fixture only')
  return original(value,**kwargs)
 psycopg.connect=guarded
 class TargetCursor:
     """Only target DB/TLS transport substitution; never synthesize query results."""
     def __init__(self,cursor):self.raw=cursor
     def __getattr__(self,key):return getattr(self.raw,key)
     def __enter__(self):return self
     def __exit__(self,*args):return self.raw.__exit__(*args)
     def execute(self,q,args=None):
         if isinstance(q,str):
             q=q.replace("current_database()='nexus_whatsapp_test_inbox'","current_database()='nexus_test'")
             for ssl in ('COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false)',
                         'COALESCE((SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()),false)',
                         '(SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid())'):
                 q=q.replace(ssl,"(current_setting('server_version_num')='160015')")
         self.raw.execute(q,args)
         return self
 import common
 from concrete_wiring import PrivateRuntimeWiring
 import concrete_wiring
 if Path(concrete_wiring.__file__).resolve()!=root/'private_maintenance/concrete_wiring.py' or concrete_wiring.implementation_digest()!=expected:raise PermissionError('Loaded candidate changed')
 from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence,FenceUnavailable
 from private_ports import PrivateMaintenancePorts
 from google.oauth2 import _client
 class Connection:
  def __init__(self):self.raw=guarded(uri)
  def __getattr__(self,k):return getattr(self.raw,k)
  def cursor(self,*a,**kw):return TargetCursor(self.raw.cursor(*a,**kw))
 env=payload['env']
 if env.get('NEXUS_META_POSTGRES_DSN')!=uri:raise PermissionError('Wrong fixture URI')
 def fixture_dsn(value):
  if value!=uri:raise PermissionError('Wrong fixture URI')
  return 'fixture_private_owner'
 with patch.object(common.migrate,'DB','nexus_test'),patch.object(common.migrate,'validate_dsn',fixture_dsn):
  deps,vault,store=common.dependencies(env,uri,Connection)
  p=payload['finite']
  def wiring():return PrivateRuntimeWiring(connect=Connection,deps=deps,store=store,vault=vault,payload=common.fixed.payload_from_env(env),user='fixture_private_owner',client_id='fixture-oauth-client',env={**env,'NEXUS_GOOGLE_CLIENT_ID':'fixture-oauth-client','NEXUS_GOOGLE_CLIENT_SECRET':'synthetic-not-production'},run_id=payload['run'],custodian_nonce=p['custodian_nonce'],approved_by=p['approved_by'],code_hash=expected,deployment_ref=p['deployment_ref'],allow_approved_profile=True,changes_enabled=True,enabled=True)
  calls=[]
  def sdk(request,token_uri,refresh_token,client_id,client_secret,scopes=None,can_retry=True):
   assert can_retry is False;calls.append(refresh_token[0])
   return ('n'*40,refresh_token,datetime.now(timezone.utc)+timedelta(hours=1),{'token_type':'Bearer','expires_in':3600,'scope':' '.join(scopes)})
  with patch.object(_client,'refresh_grant',sdk),patch.object(PostgresPilotRefreshFence,'attest_ready',side_effect=AssertionError('No readiness')),patch.object(PrivateMaintenancePorts,'cas_create',side_effect=AssertionError('No CREATE')):
   w=wiring();result=w.run_create_disabled(enabled=True);replay=wiring().run_create_disabled(enabled=True)
  assert result['status']=='CREATE_DISABLED_NOT_READY' and calls==['r','z']
  assert replay['status']=='RECONCILIATION_REQUIRED_NO_RETRY' and replay['stage']=='claim_execution'
  gate=PostgresPilotRefreshFence(connect=Connection,group_id=w.read_hash,clinic_id='nexus-piloto',run_id=w.run_id,principal='fixture_private_owner',mode='maintenance',enabled=True)
  try:
   with gate.operation(kind='request'):raise AssertionError('Admission opened')
  except FenceUnavailable:pass
  print(json.dumps({'status':result['status'],'sdk_calls':len(calls),'replay_blocked':True,'admission_blocked':True}))
if __name__=='__main__':main()
