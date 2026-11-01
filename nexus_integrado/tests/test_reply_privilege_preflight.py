"""Offline fixtures only. No DB/network/production credentials."""
import importlib.util,json,re,sys,unittest
from pathlib import Path
from unittest.mock import Mock,patch
R=Path(__file__).resolve().parents[2];BASE=R/'nexus_integrado'
if not (BASE/'nexus_adaptacao/family_pilot_schema.py').is_file():BASE=R.parent/'receipt-lock-local/nexus_integrado'
sys.path.insert(0,str(BASE))
name='nexus_adaptacao.family_pilot_receipts';spec=importlib.util.spec_from_file_location(name,R/'nexus_integrado/nexus_adaptacao/family_pilot_receipts.py');m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m)
sname='nexus_adaptacao.family_pilot_send_once';sspec=importlib.util.spec_from_file_location(sname,R/'nexus_integrado/nexus_adaptacao/family_pilot_send_once.py');sm=importlib.util.module_from_spec(sspec);sys.modules[sname]=sm;sspec.loader.exec_module(sm)
send_prepared_reply_once=sm.send_prepared_reply_once
from nexus_adaptacao import google_service_scram_pg
class Cursor:
 def __init__(self,row=(True,)):self.row=row;self.sql=[]
 def __enter__(self):return self
 def __exit__(self,*args):pass
 def execute(self,sql,args=()):self.sql.append(sql)
 def fetchone(self):return self.row
 def close(self):pass
class Conn:
 def __init__(self,cur):self.cur=cur
 def __enter__(self):return self
 def __exit__(self,*args):pass
 def cursor(self):return self.cur
class Tests(unittest.TestCase):
 def test_guard_true_is_readonly_metadata(self):
  c=Cursor();m.require_reply_privileges(c,clinic_id='nexus-piloto')
  self.assertEqual(len(c.sql),1);self.assertTrue(c.sql[0].lstrip().startswith('SELECT'))
  self.assertIn("current_user='nexus_pilot_runtime_v1'",c.sql[0]);self.assertNotIn('GRANT ',c.sql[0])
 def test_false_null_malformed_or_nonbool_denied(self):
  for row in ((False,),(None,),None,(),(1,),[True],(True,True)):
   with self.subTest(row=row),self.assertRaises(PermissionError):m.require_reply_privileges(Cursor(row),clinic_id='nexus-piloto')
 def test_actual_sender_denies_before_claim_http(self):
  c=Cursor((False,));env={k:'1' for k in ('NEXUS_META_FAMILY_PILOT_ENABLED','NEXUS_META_FAMILY_PILOT_SEND_ENABLED','NEXUS_META_FAMILY_SEND_APPROVED')}
  env.update(NEXUS_FAMILY_SEND_ALLOWED_ROLE='PAI',NEXUS_META_TEST_PHONE_NUMBER_ID=m._TEST_PHONE,NEXUS_META_EVENT_DIGEST_KEY='f'*32,NEXUS_META_ACCESS_TOKEN='synthetic-token-'+'x'*32,NEXUS_META_GRAPH_VERSION='v24.0',NEXUS_META_POSTGRES_DSN='postgresql://nexus_pilot_runtime_v1:fixture@localhost/fixture')
  with patch.object(google_service_scram_pg,'connect_service',return_value=Conn(c)),patch('urllib.request.build_opener',side_effect=AssertionError('HTTP forbidden')) as http:
   with self.assertRaises(PermissionError):send_prepared_reply_once(env,clinic_id='nexus-piloto',sender='5511999999999',event_digest='a'*64)
  http.assert_not_called();self.assertEqual(len(c.sql),3);self.assertTrue(all(s.lstrip().startswith('SELECT') for s in c.sql))
 def test_wrong_clinic_denied_before_sql_or_http(self):
  for clinic in ('other',None,'',True):
   c=Cursor()
   with self.assertRaises(PermissionError):m.require_reply_privileges(c,clinic_id=clinic)
   self.assertEqual(c.sql,[])
 def test_audit_only_missing_requirements_are_three_refs_insert(self):
  # Sanitized privilege-only fixture from reviewed catalog c1cdbb...64b4c.
  # No private artifact/credential/application row is required by this test.
  tables={rel+'.nexus_pilot_runtime_v1':['SELECT'] for rel in ('public.nexus_family_reply_refs','public.nexus_family_reply_receipts','public.nexus_family_pilot_events','public.nexus_family_pilot_contacts')}
  cols={'public.nexus_family_pilot_events.delivery_state.nexus_pilot_runtime_v1':['SELECT','INSERT','UPDATE']}
  cols.update({'public.nexus_family_reply_receipts.'+col+'.nexus_pilot_runtime_v1':['SELECT','INSERT'] for col in ('clinic_id','provider_ref','provider_state')})
  c=Cursor();m.require_reply_privileges(c,clinic_id='nexus-piloto')
  requirements=re.findall(r"\('(public\.[^']+)','([^']+)','(SELECT|INSERT|UPDATE)'\)",c.sql[0]);self.assertEqual(len(requirements),23)
  missing=[(rel,col,priv) for rel,col,priv in requirements if priv not in cols.get(rel+'.'+col+'.nexus_pilot_runtime_v1',[]) and priv not in tables.get(rel+'.nexus_pilot_runtime_v1',[])]
  self.assertEqual(missing,[('public.nexus_family_reply_refs',col,'INSERT') for col in ('clinic_id','provider_ref','event_digest')])
 def test_actual_host_builder_denies_before_read_provider(self):
  from types import SimpleNamespace
  name='nexus_adaptacao.operator_pilot_scope_pg'
  spec=importlib.util.spec_from_file_location(name,R/'nexus_integrado/nexus_adaptacao/operator_pilot_scope_pg.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
  builder=module.ScopedOperatorHostBuilder.__new__(module.ScopedOperatorHostBuilder)
  context=SimpleNamespace(clinic_id='nexus-piloto');builder._reader=Mock();builder._reader._resolve.return_value=context
  c=Cursor((False,));builder._connect=lambda:Conn(c)
  with self.assertRaises(PermissionError):builder({},context)
  builder._reader.check_read_authorization.assert_not_called();self.assertEqual(len(c.sql),1)
 def test_host_guard_before_read_or_provider_construction(self):
  source=(R/'nexus_integrado/nexus_adaptacao/operator_pilot_scope_pg.py').read_text();body=source.split('    def __call__(self,environ,context):',1)[1].split('    def two_hour_deadline',1)[0]
  self.assertLess(body.index('require_reply_privileges(cur, clinic_id=context.clinic_id)'),body.index('check_read_authorization(environ)'))
  self.assertLess(body.index('require_reply_privileges(cur, clinic_id=context.clinic_id)'),body.index('build_scoped_current_family_provider'))
if __name__=='__main__':unittest.main()
