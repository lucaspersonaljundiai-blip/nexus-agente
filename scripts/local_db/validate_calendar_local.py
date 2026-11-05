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
from threading import Timer, Event as CompletionEvent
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

def validate_process_checkpoint(value):
 """Accept only bounded fictional provider state, never connections or custody."""
 fields={'version','pid','confirm','event','sends','calls','checks','ack_observed'}
 allowed_checks={'authority_binding_rls_not_caller_clinic_setting','runtime_cannot_mutate_authority',
  'fresh_process_local_host_and_empty_handoff','authenticated_start_csrf_and_session_real_pg',
  'webhook_unavailable_before_start','fictional_briefing_collected_before_offer',
  'google_read_to_persisted_offer','selection_refresh_without_booking'}
 if (type(value) is not dict or set(value)!=fields or type(value['version']) is not int
     or value['version']!=1 or type(value['pid']) is not int or value['pid']<=0
     or value['ack_observed'] is not True or type(value['confirm']) is not str
     or type(value['checks']) is not dict or set(value['checks'])!=allowed_checks
     or not all(v is True for v in value['checks'].values())):raise ValueError('Invalid fictional checkpoint')
 if len(json.dumps(value).encode())>262144:raise ValueError('Checkpoint too large')
 parsed=p._parse(value['confirm'].encode(),phone_id=PHONE)
 if (parsed.get('kind')!='message' or parsed.get('input_kind')!='button_reply'
     or parsed.get('sender')!=PATIENT or not parsed['provider_id'].startswith('wamid.synthetic.calendar.in.')):
  raise ValueError('Invalid fictional confirmation')
 event=value['event']
 if (type(event) is not dict or event.get('summary')!='NEXUS - TESTE FICTICIO'
     or event.get('etag')!='"synthetic-v1"' or event.get('status')!='confirmed'
     or set(event)-{'id','summary','status','transparency','start','end','extendedProperties','etag'}):
  raise ValueError('Invalid fictional event')
 calls=value['calls'];sends=value['sends']
 if (type(calls) is not list or not 1<=len(calls)<=100 or calls.count('POST')!=1
     or any(c not in ('READ','GET','POST') for c in calls)
     or type(sends) is not list or not 1<=len(sends)<=32):raise ValueError('Invalid fictional calls')
 confirmations=0
 for index,item in enumerate(sends):
  if type(item) not in (list,tuple) or len(item)!=2:raise ValueError('Invalid fictional send')
  payload,identity=item
  if (type(payload) is not dict or payload.get('to')!=PATIENT
      or payload.get('messaging_product')!='whatsapp'
      or set(payload)-{'messaging_product','recipient_type','to','type','text','interactive'}
      or identity!='wamid.synthetic.calendar.'+str(index)):raise ValueError('Invalid fictional send')
  if payload.get('text',{}).get('body','').startswith('Agendamento de teste confirmado'):confirmations+=1
 if confirmations!=1:raise ValueError('One fictional patient confirmation required')
 return value


def journey(dsn,database,provider,connect,calls,snapshot,writepolicies,writevault,*,lose_create_response=False,professional_notice=False,supervised=False,lifecycle=None,notice_recovery=False,process_checkpoint=None,resume_checkpoint=None):
 exclusive_name(database)
 checked_dsn(dsn,database)
 if type(professional_notice) is not bool or (professional_notice and lose_create_response):
  raise ValueError('Professional journey supports normal CREATE only')
 if type(supervised) is not bool or (supervised and lose_create_response):
  raise ValueError('Supervised rehearsal supports normal CREATE only')
 if lifecycle not in (None,'cancel','reschedule') or (lifecycle and not supervised):
  raise ValueError('Lifecycle rehearsal requires supervised mode')
 if (type(notice_recovery) is not bool or (notice_recovery and
     (not professional_notice or not supervised or lifecycle is not None))):
  raise ValueError('Notice recovery requires supervised CREATE with professional channel')
 if ((process_checkpoint is not None and not callable(process_checkpoint))
     or ((process_checkpoint is not None or resume_checkpoint is not None) and not notice_recovery)
     or (process_checkpoint is not None and resume_checkpoint is not None)):
  raise ValueError('Process checkpoint requires the isolated recovery rehearsal')
 if resume_checkpoint is not None:validate_process_checkpoint(resume_checkpoint)
 if professional_notice and resume_checkpoint is None:install_professional_structure(database)
 clock=lambda:datetime.now(timezone.utc)
 contact=p._digest(KEY,'family_contact',CLINIC,PATIENT)
 if resume_checkpoint is None:
  maintenance("INSERT INTO nexus_family_pilot_contacts(clinic_id,role,contact_digest,consent_confirmed) VALUES ('nexus-piloto','PAI','"+contact+"',true); INSERT INTO nexus_family_pilot_window(clinic_id,opens_at,closes_at) VALUES ('nexus-piloto',CURRENT_TIMESTAMP-interval '1 second',CURRENT_TIMESTAMP+interval '299 seconds');",database)
  if lifecycle or notice_recovery:
   maintenance("""BEGIN;
    INSERT INTO nexus_family_pilot_window_history
     (run_id,clinic_id,opens_at,closes_at,duration_seconds,source_created_at,
      previous_run_id,actor_id,approval_id,reason,recorded_at)
    SELECT 'synthetic-replay-run',clinic_id,opens_at,opens_at+interval '2 hours',7200,
     created_at,NULL,'synthetic-actor','synthetic-approval','disposable rehearsal only',clock_timestamp()
    FROM nexus_family_pilot_window WHERE clinic_id='nexus-piloto';
    UPDATE nexus_family_pilot_window SET duration_seconds=7200,
     closes_at=opens_at+interval '2 hours',active_run_id='synthetic-replay-run'
    WHERE clinic_id='nexus-piloto';
    COMMIT;""",database)
 event=[None];sends=[];timers=[];checks={};seq=0;last_raw=[None];recovery_ready=[False]
 acknowledged={};completed_responses={}
 if resume_checkpoint is not None:
  event[0]=copy.deepcopy(resume_checkpoint['event'])
  sends.extend(copy.deepcopy(resume_checkpoint['sends']))
  calls.extend(resume_checkpoint['calls'])
  checks.update(resume_checkpoint['checks'])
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
  if request.method in ('PATCH','DELETE'):
   assert lifecycle and event[0] is not None
   assert query("SELECT count(*) FROM morpheus_changes_v1.operations WHERE state='claimed'")==[(1,)]
   if request.method=='DELETE':
    assert lifecycle=='cancel';event[0]=None;return HttpResponse(204)
   assert lifecycle=='reschedule'
   event[0].update(copy.deepcopy(request.body));event[0]['etag']='"synthetic-v2"'
   return HttpResponse(200,copy.deepcopy(event[0]))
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
 if lifecycle or notice_recovery:
  from nexus_adaptacao.family_cancel_integration_pg import FamilyCancelIntegrationPG,stage_initial_booking
  composition._cancel=FamilyCancelIntegrationPG(provider=provider,factory=composition._adapter._candidate,
   enabled=True,cancel_enabled=True,reschedule_enabled=True,run_window_required=True)
  composition._cancel._refresh=lambda clinic,active:worker.refresh_before_offer(clinic_id=clinic,still_active=active)
  composition._adapter._stage_initial_booking=stage_initial_booking
 queue=ReservedQueue(capacity=2,enabled=True)
 control=None;host=None;task_done=None;task_errors=[]
 if supervised:
  from threading import Event
  from types import SimpleNamespace
  from nexus_adaptacao.google_integration_runtime import GoogleIntegrationRuntime
  from nexus_adaptacao.family_supervised_host import create_supervised_host
  from nexus_adaptacao.operator_supervisor_control import OperatorSupervisorControl,START,STOP
  runtime=GoogleIntegrationRuntime({'NEXUS_GOOGLE_ORIGIN':'https://fixture.invalid'},read_reader_factory=lambda oauth:worker._authority._reader)
  host=create_supervised_host(google_runtime=runtime,worker=worker,clock=clock,capacity=2,enabled=True)
  control=OperatorSupervisorControl(runtime=runtime,resolver=worker._authority._reader._resolve,
   origin='https://fixture.invalid',clock=clock,host_builder=lambda environ,context:host,enabled=True)
  control.initialize_worker(SimpleNamespace(cfg=SimpleNamespace(workers=1,threads=2)))
  if process_checkpoint is not None or resume_checkpoint is not None:
   assert host._pid==os.getpid() and host._handoff._pid==os.getpid()
   assert host._thread is None and host._handoff._entry is None
   try:host._queue.take()
   except QueueUnavailable:pass
   else:raise AssertionError('New host queue was not empty')
   checks['fresh_process_local_host_and_empty_handoff']=True
  task_done=Event();task_done.set();original_publish=host._queue.publish
  def observe_publish(ticket,task,cleanup):
   task_done.clear()
   def observed_task():
    try:return task()
    except BaseException as exc:
     task_errors.append(type(exc).__name__);raise
    finally:task_done.set()
   return original_publish(ticket,observed_task,cleanup)
  host._queue.publish=observe_publish
  def operate(path,csrf=None):
   out={};context=worker._authority._context
   req=dict(snapshot._environ,REQUEST_METHOD='POST',PATH_INFO=path,
    HTTP_ORIGIN='https://fixture.invalid',CONTENT_LENGTH='0',QUERY_STRING='',
    HTTP_X_CSRF_TOKEN=context.csrf_token if csrf is None else csrf)
   body=b''.join(control(req,lambda status,headers:out.update(status=status)))
   return out['status'],json.loads(body)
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
    acknowledged[digest]=status
  sig=hmac.new(SECRET,raw,hashlib.sha256).hexdigest() if valid else '0'*64
  parsed=p._parse(raw,phone_id=PHONE)
  response_digest=p._digest(KEY,'family_pilot_event',CLINIC,parsed['kind'],parsed['provider_id'],parsed.get('status',''))
  response_complete=CompletionEvent();completed_responses[response_digest]=response_complete
  target=control if supervised else application
  options={} if supervised else dict(calendar_pilot=composition,recipient_handoff=handoff,pilot_queue=queue)
  body=b''.join(target({'PATH_INFO':'/webhooks/whatsapp','REQUEST_METHOD':'POST','CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'QUERY_STRING':'','wsgi.input':io.BytesIO(raw),'HTTP_X_HUB_SIGNATURE_256':'sha256='+sig},ack,**options))
  response_complete.set()  # WSGI iterable fully consumed, before awaiting worker.
  if supervised:
   assert task_done.wait(15) and not task_errors,'Supervised task failed or timed out'
  elif result['status']=='200 OK':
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
  with patch.dict(os.environ,env,clear=True),patch('urllib.request.build_opener',return_value=Transport()),patch('socket.create_connection',side_effect=AssertionError('External network forbidden')):
   if supervised:
    out={}
    b''.join(control({'PATH_INFO':'/webhooks/whatsapp'},lambda status,headers:out.update(status=status)))
    assert out['status']=='503 Service Unavailable'
    assert operate(START,csrf='invalid')[0]=='403 Forbidden' and host._thread is None
    status,result=operate(START)
    assert status=='200 OK' and result['supervisor_active'] and host._thread.is_alive()
    checks['authenticated_start_csrf_and_session_real_pg']=True
    checks['webhook_unavailable_before_start']=True
   if resume_checkpoint is not None:
    confirm=resume_checkpoint['confirm'].encode()
   else:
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
     if notice_recovery:
      # Fault injection after patient acceptance, before any professional claim.
      # This is a boundary failure, not an OS process kill/restart demonstration.
      def interrupted(*args,**kwargs):
       if process_checkpoint is not None:
        raw=last_raw[0]
        parsed=p._parse(raw,phone_id=PHONE)
        source=p._digest(KEY,'family_pilot_event',CLINIC,parsed['kind'],parsed['provider_id'],parsed.get('status',''))
        # query() opens another connection, so uncommitted rows cannot pass.
        assert query('''SELECT e.delivery_state,count(r.event_digest)
         FROM nexus_family_pilot_events e JOIN nexus_family_reply_refs r
          ON r.clinic_id=e.clinic_id AND r.event_digest=e.event_digest
         WHERE e.clinic_id=%s AND e.event_digest=%s AND e.sender_digest=%s
         GROUP BY e.delivery_state''',(CLINIC,source,contact))==[('accepted',1)]
        assert query('SELECT count(*) FROM nexus_operator_whatsapp_attempts')==[(0,)]
        assert completed_responses[source].wait(2) and acknowledged.get(source)=='200 OK'
        saved=dict(version=1,pid=os.getpid(),confirm=raw.decode(),event=copy.deepcopy(event[0]),
         sends=copy.deepcopy(sends),calls=list(calls),checks=dict(checks),ack_observed=True)
        validate_process_checkpoint(saved)
        process_checkpoint(saved)
        raise AssertionError('Checkpoint callback returned without process termination')
       raise RuntimeError('Synthetic interruption before notice claim')
      with patch('nexus_adaptacao.family_professional_notice.notify_applied_booking',
                 side_effect=interrupted) as interrupted_notice:
       confirm=send(p._offer_code(offer,slot,'confirm',KEY),'button_reply')
       interrupted_notice.assert_called_once()
     else:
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
   if notice_recovery:
    assert query('SELECT count(*) FROM nexus_operator_whatsapp_attempts')==[(0,)]
    assert not any(payload['to']==PROFESSIONAL for payload,_ in sends)
    assert query("SELECT count(*) FROM nexus_family_pilot_events WHERE reply_text LIKE 'Agendamento de teste confirmado%' AND delivery_state='accepted'")==[(1,)]
    previous_notice=(len(sends),len(calls),len(patient_sends()))
    assert request(confirm)[0]=='503 Service Unavailable'
    assert (len(sends),len(calls),len(patient_sends()))==previous_notice
    checks['unclaimed_notice_boundary_failure_preserves_patient_confirmation']=True
    checks['notice_recovery_default_off_has_no_effects']=True
    with patch.dict(os.environ,{'NEXUS_BOOKING_PROFESSIONAL_NOTICE_RECOVERY_ENABLED':'1'}):
     assert request(confirm,valid=False)[0]=='403 Forbidden'
     assert (len(sends),len(calls),len(patient_sends()))==previous_notice
     assert request(confirm)[0]=='200 OK'
     after_notice=(len(sends),len(calls),len(patient_sends()))
     assert query('SELECT count(*) FROM nexus_operator_whatsapp_attempts')==[(1,)]
     assert request(confirm)[0]=='200 OK'
     assert (len(sends),len(calls),len(patient_sends()))==after_notice
     assert query('SELECT count(*) FROM nexus_operator_whatsapp_attempts')==[(1,)]
     checks['notice_recovery_enabled_replay_does_not_repeat_attempt']=True
    assert len(sends)==previous_notice[0]+1
    assert (len(calls),len(patient_sends()))==previous_notice[1:]
    assert query('SELECT state FROM nexus_operator_whatsapp_attempts')==[('accepted',)]
    checks['signed_redelivery_recovers_only_unclaimed_professional_notice']=True
    checks['notice_recovery_does_not_repeat_google_or_patient']=True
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
   if lifecycle:
    old_event=copy.deepcopy(event[0])
    send('CANCELAR' if lifecycle=='cancel' else 'REMARCAR')
    assert event[0]==old_event and calls.count('PATCH')==calls.count('DELETE')==0
    challenge,snapshot_json=query('SELECT challenge,snapshot_json FROM nexus_family_cancel_confirmations')[0]
    assert json.loads(snapshot_json)['run']['run_id']=='synthetic-replay-run'
    checks['finite_change_run_window_checked']=True
    button=composition._cancel._button(KEY,CLINIC,contact,challenge,snapshot_json,'confirm')
    change_raw=send(button,'button_reply')
    assert query('SELECT operation,state FROM morpheus_changes_v1.operations')==[(lifecycle,'applied')]
    assert query('SELECT active,pending,revision FROM morpheus_changes_v1.bookings')==[(lifecycle=='reschedule',None,1)]
    assert calls.count('DELETE' if lifecycle=='cancel' else 'PATCH')==1
    if lifecycle=='cancel':assert event[0] is None
    else:
     target=json.loads(snapshot_json)['target']
     from nexus_adaptacao.calendar_write_candidate import _instant
     assert event[0]['id']==old_event['id'] and event[0]['start']['dateTime']==_instant(datetime.fromisoformat(target['start']))
     assert event[0]['end']['dateTime']==_instant(datetime.fromisoformat(target['end']))
     assert query('SELECT starts,ends FROM morpheus_changes_v1.bookings')==[(datetime.fromisoformat(target['start']),datetime.fromisoformat(target['end']))]
    assert len(patient_sends())>0 and ('Cancelamento' if lifecycle=='cancel' else 'Remarcacao') in json.dumps(patient_sends()[-1][0])
    assert len([x for x in sends if x[0]['to']==PROFESSIONAL])==1
    previous_change=(len(sends),len(calls))
    replay_change,_=request(change_raw)
    assert replay_change=='200 OK' and (len(sends),len(calls))==previous_change
    checks[lifecycle+'_two_decisions_applied_and_patient_notified']=True
    checks[lifecycle+'_completed_replay_200_without_new_effects']=True
   if supervised:
    status,result=operate(STOP)
    assert status=='200 OK' and result['shutdown_complete'] and not host._thread.is_alive()
    checks['supervised_consumer_completed_signed_journey']=True
    checks['authenticated_stop_consumer_terminated']=True
   if lose_create_response:assert checks.get('unknown_create_reconciled_get_only_no_duplicate') is True
   return checks
 finally:
  if control is not None:control.close()
  if host is not None:assert host.stop(timeout=2),'Consumer still running'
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

