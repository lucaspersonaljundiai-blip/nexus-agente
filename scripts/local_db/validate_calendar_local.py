"""Actual signed host/queue/worker + real PG; synthetic authority and provider HTTP."""
from pathlib import Path
import sys
import json
from datetime import datetime, timezone
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'nexus_integrado'))
from ephemeral_local import ephemeral_database,maintenance,exclusive_name,checked_dsn
from synthetic_calendar_authority import synthetic_authority
import copy,hashlib,hmac,io,os,uuid
from datetime import timedelta
from threading import Timer
from nexus_adaptacao.calendar_write_candidate import HttpResponse
from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG
from nexus_adaptacao.family_calendar_pilot_composition import FamilyCalendarPilotComposition
from nexus_adaptacao.family_supervised_calendar_worker import SupervisedCalendarWorker
from nexus_adaptacao.family_ephemeral_recipient import EphemeralRecipientHandoff
from nexus_adaptacao.family_reserved_queue import ReservedQueue,QueueUnavailable
from nexus_adaptacao.meta_webhook_application import application
from nexus_adaptacao import family_pilot_pg as p
from nexus_adaptacao import family_pilot_receipts as receipts

KEY=b'synthetic-local-journey-digest-key-123456789'
SECRET=b'synthetic-local-journey-signature-key-123456789'
CLINIC='nexus-piloto';PHONE='1368227223044885';PATIENT='0000000000001'
PROFESSIONAL='5511900000002'

def install_professional_structure(database):
 exclusive_name(database)
 source=Path(__file__).with_name('operator_channel_structure.sql').read_text()
 guard="current_database()<>'nexus_pilot_local'"
 if source.count(guard)!=1:raise ValueError('Unexpected operator structure guard')
 maintenance('BEGIN;'+source.replace(guard,"current_database()<>'"+database+"'")+'COMMIT;',database)

def journey(dsn,database,provider,connect,calls,snapshot,writepolicies,writevault,*,lose_create_response=False,professional_notice=False):
 exclusive_name(database)
 checked_dsn(dsn,database)
 if type(professional_notice) is not bool or (professional_notice and lose_create_response):
  raise ValueError('Professional journey supports normal CREATE only')
 if professional_notice:install_professional_structure(database)
 clock=lambda:datetime.now(timezone.utc)
 contact=p._digest(KEY,'family_contact',CLINIC,PATIENT)
 maintenance("INSERT INTO nexus_family_pilot_contacts(clinic_id,role,contact_digest,consent_confirmed) VALUES ('nexus-piloto','PAI','"+contact+"',true); INSERT INTO nexus_family_pilot_window(clinic_id,opens_at,closes_at) VALUES ('nexus-piloto',CURRENT_TIMESTAMP-interval '1 second',CURRENT_TIMESTAMP+interval '299 seconds');",database)
 event=[None];sends=[];timers=[];checks={};seq=0;last_raw=[None];recovery_ready=[False]
 def query(sql,args=None):
  with connect() as c:return c.execute(sql,args).fetchall()
 with connect() as c:
  assert c.execute('SELECT count(*) FROM nexus_operator_pilot_scope_v1.scopes').fetchone()==(1,)
  c.execute("SET LOCAL app.clinic_id='foreign-clinic'")
  assert c.execute('SELECT count(*) FROM nexus_operator_pilot_scope_v1.scopes').fetchone()==(1,)
  c.rollback()
 checks['authority_binding_rls_not_caller_clinic_setting']=True
 import psycopg
 try:
  with connect() as c:c.execute('UPDATE nexus_operator_pilot_scope_v1.scopes SET enabled=false')
 except psycopg.errors.InsufficientPrivilege:checks['runtime_cannot_mutate_authority']=True
 else:raise AssertionError('Authority mutation permitted')
 def google(request):
  calls.append(request.method)
  if request.method=='GET' and event[0] and lose_create_response and not recovery_ready[0]:return HttpResponse(503)
  if request.method=='GET':return HttpResponse(200,copy.deepcopy(event[0])) if event[0] else HttpResponse(404)
  assert request.method=='POST' and event[0] is None
  assert query("SELECT count(*) FROM nexus_family_calendar_writes WHERE state='attempted'")==[(1,)]
  event[0]=copy.deepcopy(request.body);event[0]['etag']='"synthetic-v1"'
  if lose_create_response:raise TimeoutError('Synthetic lost CREATE response')
  return HttpResponse(201,copy.deepcopy(event[0]))
 from nexus_adaptacao.family_operator_write_factory import build_operator_write_pilot
 composition,worker=build_operator_write_pilot(provider=provider,authority=provider._current_read_authority,snapshot_reader=snapshot,policies=writepolicies,vault=writevault,transport_factory=lambda grant:google,clock=clock,enabled=True)
 composition._offer_refresh=lambda clinic:worker.refresh_before_offer(clinic_id=clinic,still_active=lambda:True)
 def schedule(deadline,callback):
  timer=Timer(max(0,(deadline-clock()).total_seconds()),callback);timer.daemon=True;timer.start();timers.append(timer);return timer
 handoff=EphemeralRecipientHandoff(worker=worker,schedule_expiry=schedule,clock=clock,enabled=True)
 queue=ReservedQueue(capacity=2,enabled=True)
 env={'NEXUS_META_PROBE_ENABLED':'1','NEXUS_META_APP_SECRET':SECRET.decode(),'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({CLINIC:PHONE}),'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_TEST_PHONE_NUMBER_ID':PHONE,'NEXUS_META_EVENT_DIGEST_KEY':KEY.decode(),'NEXUS_META_POSTGRES_DSN':dsn,'NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1','NEXUS_META_FAMILY_SEND_APPROVED':'1','NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI','NEXUS_META_ACCESS_TOKEN':'synthetic-never-real-'+'x'*40,'NEXUS_META_GRAPH_VERSION':'v24.0','NEXUS_META_FAMILY_INTERACTIVE_BUTTONS_ENABLED':'1'}
 if professional_notice:
  env.update({'NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED':'1',
   'NEXUS_OPERATOR_WHATSAPP_ENABLED':'1','NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO':PROFESSIONAL,
   'NEXUS_OPERATOR_WHATSAPP_TOKEN_SHA256':hashlib.sha256(b'synthetic-local-professional-token').hexdigest(),
   'NEXUS_META_TEST_CLINIC_ID':CLINIC})
 def patient_sends():return [(payload,identity) for payload,identity in sends if payload['to']==PATIENT]
 class Response:
  status=200
  def __enter__(self):return self
  def __exit__(self,*args):pass
  def read(self,n):return json.dumps({'messages':[{'id':sends[-1][1]}]}).encode()
 class Transport:
  def open(self,req,timeout):
   assert req.full_url.startswith('https://graph.facebook.com/')
   payload=json.loads(req.data)
   if payload['to']==PROFESSIONAL:
    assert professional_notice
    assert query("SELECT count(*) FROM nexus_family_calendar_writes WHERE state='applied'")==[(1,)]
    assert query("SELECT count(*) FROM nexus_operator_whatsapp_attempts WHERE state='attempted'")==[(1,)]
    assert query("SELECT count(*) FROM nexus_family_pilot_events WHERE reply_text LIKE 'Agendamento de teste confirmado%' AND delivery_state='accepted'")==[(1,)]
    checks['professional_send_after_durable_applied_and_patient_acceptance']=True
   sends.append((payload,'wamid.synthetic.calendar.'+str(len(sends))))
   return Response()
 def request(raw,valid=True):
  result={}
  def ack(status,headers):
   result['status']=status
   if status=='200 OK':
    parsed=p._parse(raw,phone_id=PHONE)
    digest=p._digest(KEY,'family_pilot_event',CLINIC,parsed['kind'],parsed['provider_id'],parsed.get('status',''))
    if professional_notice and parsed['kind']=='status' and parsed['sender']==PROFESSIONAL:
     assert query('SELECT count(*) FROM nexus_operator_whatsapp_receipts')==[(1,)]
     checks['professional_receipt_durable_before_ack']=True
    else:
     assert query('SELECT count(*) FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s',(CLINIC,digest))==[(1,)]
  sig=hmac.new(SECRET,raw,hashlib.sha256).hexdigest() if valid else '0'*64
  body=b''.join(application({'PATH_INFO':'/webhooks/whatsapp','REQUEST_METHOD':'POST','CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'QUERY_STRING':'','wsgi.input':io.BytesIO(raw),'HTTP_X_HUB_SIGNATURE_256':'sha256='+sig},ack,calendar_pilot=composition,recipient_handoff=handoff,pilot_queue=queue))
  if result['status']=='200 OK':
   try:task=queue.take()
   except QueueUnavailable:pass
   else:task()
  return result['status'],body
 def send(text,kind='text'):
  nonlocal seq
  seq+=1;m={'from':PATIENT,'id':'wamid.synthetic.calendar.in.'+str(seq),'type':'text' if kind=='text' else 'interactive'}
  m.update({'text':{'body':text}} if kind=='text' else {'interactive':{'type':kind,kind:{'id':text}}})
  raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':PHONE},'messages':[m]}}]}]}).encode()
  last_raw[0]=raw
  status,body=request(raw);assert status=='200 OK',(status,body.decode());return raw
 try:
  with patch.dict(os.environ,env,clear=True),patch('urllib.request.build_opener',return_value=Transport()):
   for text in ('NEXUS PILOTO','1','1','2'):send(text)
   assert query('SELECT stage,motive,visit_kind,exams,exam_kind FROM nexus_family_pilot_sessions WHERE contact_digest=%s',(contact,))==[('slots','avaliacao_ficticia','primeira_consulta','nao',None)]
   checks['fictional_briefing_collected_before_offer']=True
   offer=json.loads(query('SELECT offer_snapshot FROM nexus_family_pilot_sessions WHERE contact_digest=%s',(contact,))[0][0])
   assert offer['ttl_seconds']==300 and offer['calendar_bindings'];slot=offer['options'][0][0]
   assert calls.count('READ')>=1;checks['google_read_to_persisted_offer']=True
   send(p._offer_code(offer,slot,'select',KEY),'list_reply')
   assert query('SELECT count(*) FROM nexus_family_pilot_bookings')==[(0,)]
   assert calls.count('READ')>=2;checks['selection_refresh_without_booking']=True
   offer=json.loads(query('SELECT offer_snapshot FROM nexus_family_pilot_sessions WHERE contact_digest=%s',(contact,))[0][0])
   try:
    confirm=send(p._offer_code(offer,slot,'confirm',KEY),'button_reply')
   except PermissionError:
    if not lose_create_response:raise
    confirm=last_raw[0]
    assert query('SELECT state FROM nexus_family_calendar_writes')==[('unknown',)]
    assert query('SELECT state,occupancy_state FROM trinity_test_booking_claim')==[('unknown','held')]
    assert not any('confirmado na agenda' in json.dumps(payload) for payload,_ in sends)
    operation=query('SELECT operation_id FROM nexus_family_calendar_writes')[0][0]
    recovery_ready[0]=True
    before=list(calls)
    result=worker.run_once(clinic_id=CLINIC,operation_id=operation)
    assert result.state=='applied' and calls[len(before):]==['GET']
    parsed=p._parse(confirm,phone_id=PHONE)
    digest=p._digest(KEY,'family_pilot_event',CLINIC,parsed['kind'],parsed['provider_id'],parsed.get('status',''))
    from nexus_adaptacao.family_pilot_send_once import send_prepared_reply_once
    sent=send_prepared_reply_once(env,clinic_id=CLINIC,sender=PATIENT,event_digest=digest,pre_http_check=lambda:bool(composition._adapter._candidate.check_ready()))
    assert sent['meta_accepted']
    checks['unknown_create_reconciled_get_only_no_duplicate']=True

   assert query('SELECT count(*) FROM nexus_family_pilot_bookings')==[(1,)]
   assert query('SELECT motive,visit_kind,exams,exam_kind FROM nexus_family_pilot_bookings WHERE contact_digest=%s',(contact,))==[('avaliacao_ficticia','primeira_consulta','nao',None)]
   checks['fictional_briefing_persisted_in_booking']=True
   assert query('SELECT state FROM nexus_family_calendar_writes')==[('applied',)]
   assert query('SELECT state,occupancy_state FROM trinity_test_booking_claim')==[('applied','held')]
   assert event[0] and calls.count('POST')==1;checks['one_confirmed_booking_google_event_and_shared_hold']=True
   assert 'confirmado' in json.dumps(patient_sends()[-1][0]);checks['confirmation_after_google_applied']=True
   parsed=p._parse(confirm,phone_id=PHONE);digest=p._digest(KEY,'family_pilot_event',CLINIC,parsed['kind'],parsed['provider_id'],parsed.get('status',''))
   receipt=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':PHONE},'statuses':[{'id':patient_sends()[-1][1],'recipient_id':PATIENT,'status':'delivered'}]}}]}]}).encode()
   assert request(receipt)[0]=='200 OK'
   with connect() as c:assert receipts.inspect_reply_receipts(c.cursor(),clinic_id=CLINIC,event_digest=digest)['delivery_confirmed']
   checks['patient_receipt_correlated']=True
   if professional_notice:
    from nexus_adaptacao import operator_whatsapp_send as operator
    professional_sends=[(payload,identity) for payload,identity in sends if payload['to']==PROFESSIONAL]
    assert len(professional_sends)==1 and PROFESSIONAL!=PATIENT
    operation=query('SELECT operation_id FROM nexus_family_calendar_writes')[0][0]
    identity=json.dumps([CLINIC,operation],separators=(',',':'),ensure_ascii=True)
    request_id='booking-notice-v1-'+hashlib.sha256(identity.encode()).hexdigest()
    config=operator._config(env)
    assert operator.status(config,request_id)['provider_accepted']
    assert not operator.status(config,request_id)['delivery_confirmed']
    professional_receipt=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':PHONE},'statuses':[{'id':professional_sends[0][1],'recipient_id':PROFESSIONAL,'status':'delivered'}]}}]}]}).encode()
    assert request(professional_receipt,valid=False)[0]=='403 Forbidden'
    assert query('SELECT count(*) FROM nexus_operator_whatsapp_receipts')==[(0,)]
    assert request(professional_receipt)[0]=='200 OK'
    assert operator.status(config,request_id)['delivery_confirmed']
    checks['professional_signed_receipt_same_create_operation']=True
    checks['distinct_patient_and_professional_recipients']=True
   previous=(len(sends),calls.count('POST'))
   replay_status,_=request(confirm)
   assert replay_status=='200 OK' and (len(sends),calls.count('POST'))==previous
   checks['confirmation_replay_no_extra_event_or_send']=True
   checks['committed_before_ack']=True
   if lose_create_response:assert checks.get('unknown_create_reconciled_get_only_no_duplicate') is True
   return checks
 finally:
  queue.shutdown();handoff.cancel()
  for timer in timers:timer.cancel()

def main():
 cfg=json.loads(Path('/home/lucas/.config/nexus/pilot.json').read_text())
 cases={}
 for recovery in (False,True):
  with ephemeral_database(cfg['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']) as (dsn,database):
   with synthetic_authority(dsn,database) as (provider,calls,connect,snapshot,policies,vault):
    result=journey(dsn,database,provider,connect,calls,snapshot,policies,vault,lose_create_response=recovery)
    assert all(result.values())
    cases['lost_create_response' if recovery else 'normal']=result
  assert maintenance("SELECT count(*) FROM pg_database WHERE datname='"+database+"';")=='0'
 print(json.dumps({'checks':cases,'google_and_meta':'SIMULATED','sql_and_authority_repositories':'REAL_POSTGRESQL',
  'write_vault_exercised':True,'supervisor_start_called':False,'automatic_professional_bridge':False,
  'exclusive_databases_removed':2,'persistent_database_written':False,'complete_integrated_journey':False},sort_keys=True))

if __name__=='__main__':
 try:main()
 except Exception as exc:
  print(json.dumps({'pass':False,'error_type':type(exc).__name__}))
  raise SystemExit(1) from None

