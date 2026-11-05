"""Real local PostgreSQL + signed WSGI family journey; ONLY Meta HTTP is fake.
Exercises the built-in fictional scheduling lane, NOT Google Calendar composition.
Opt-in maintenance execution only; creates an exclusive disposable database.
Never writes or cleans rows in the persistent pilot database.
"""
import hashlib,hmac,io,json,os,sys,uuid
from pathlib import Path
from unittest.mock import patch
import psycopg
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'nexus_integrado'))
from ephemeral_local import ephemeral_database, maintenance, exclusive_name, checked_dsn
from nexus_adaptacao import family_pilot_pg as p
from nexus_adaptacao import family_pilot_receipts as receipts
from nexus_adaptacao.meta_webhook_application import application
CLINIC='nexus-piloto';PHONE='1368227223044885';PATIENT='0000000000001';DOCTOR='0000000000002'
KEY=b'synthetic-local-journey-digest-key-123456789';SECRET=b'synthetic-local-journey-signature-key-123456789'
TABLES=['nexus_family_reply_receipts','nexus_family_reply_refs','nexus_family_pilot_audit','nexus_family_pilot_meta_statuses','nexus_family_pilot_bookings','nexus_family_pilot_sessions','nexus_family_pilot_events','nexus_family_pilot_contacts','nexus_family_pilot_window']
def run_journey(dsn, database):
 exclusive_name(database)
 checked_dsn(dsn, database)
 def admin(query):return maintenance(query,database)
 def query(q,args=()):
  with psycopg.connect(dsn) as c:return c.execute(q,args).fetchall()
 assert query('SELECT current_database(),current_user,session_user')==[(database,'nexus_pilot_runtime_v1','nexus_pilot_runtime_v1')]
 for table in TABLES:assert admin("SELECT count(*) FROM "+table+" WHERE clinic_id='nexus-piloto';")=='0','Fixture target is not empty'
 contact=p._digest(KEY,'family_contact',CLINIC,PATIENT);doctor=p._digest(KEY,'family_contact',CLINIC,DOCTOR)
 env={'NEXUS_META_PROBE_ENABLED':'1','NEXUS_META_APP_SECRET':SECRET.decode(),'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({CLINIC:PHONE}),'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_TEST_PHONE_NUMBER_ID':PHONE,'NEXUS_META_EVENT_DIGEST_KEY':KEY.decode(),'NEXUS_META_POSTGRES_DSN':dsn,'NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1','NEXUS_META_FAMILY_SEND_APPROVED':'1','NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI','NEXUS_META_ACCESS_TOKEN':'synthetic-never-real-'+'x'*40,'NEXUS_META_GRAPH_VERSION':'v24.0','NEXUS_META_FAMILY_INTERACTIVE_BUTTONS_ENABLED':'1'}
 sends=[];checks={};fail_next=[False];ack_checks=[];seq=0;prefix=uuid.uuid4().hex
 class Response:
  status=200
  def __enter__(self):return self
  def __exit__(self,*args):pass
  def read(self,n):return json.dumps({'messages':[{'id':sends[-1][1]}]}).encode()
 class Transport:
  def open(self,req,timeout):
   assert req.full_url.startswith('https://graph.facebook.com/')
   sends.append((json.loads(req.data),'wamid.synthetic.'+prefix+'.'+str(len(sends))))
   if fail_next[0]:
    fail_next[0]=False;raise OSError("Synthetic unknown provider outcome")
   return Response()
 def request(raw,valid=True):
  result={};sig=hmac.new(SECRET,raw,hashlib.sha256).hexdigest() if valid else '0'*64
  def acknowledged(status,headers):
   result['status']=status
   if status=='200 OK':
    parsed=p._parse(raw,phone_id=PHONE)
    digest=p._digest(KEY,'family_pilot_event',CLINIC,parsed['kind'],parsed['provider_id'],parsed.get('status',''))
    assert query('SELECT count(*) FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s',(CLINIC,digest))==[(1,)]
    ack_checks.append(True)
  body=b''.join(application({'PATH_INFO':'/webhooks/whatsapp','REQUEST_METHOD':'POST','CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'QUERY_STRING':'','wsgi.input':io.BytesIO(raw),'HTTP_X_HUB_SIGNATURE_256':'sha256='+sig},acknowledged))
  return result['status'],body
 def raw(text,person=PATIENT,kind='text'):
  nonlocal seq
  seq+=1;m={'from':person,'id':'wamid.synthetic.'+prefix+'.in.'+str(seq),'type': 'text' if kind=='text' else 'interactive'}
  m.update({'text':{'body':text}} if kind=='text' else {'interactive':{'type':kind,kind:{'id':text}}})
  return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':PHONE},'messages':[m]}}]}]}).encode()
 def send(text,person=PATIENT,kind='text'):
  data=raw(text,person,kind);out=request(data);assert out[0]=='200 OK',out[0];return data
 admin("INSERT INTO nexus_family_pilot_contacts(clinic_id,role,contact_digest,consent_confirmed) VALUES ('nexus-piloto','PAI','"+contact+"',true),('nexus-piloto','MEDICO','"+doctor+"',true); INSERT INTO nexus_family_pilot_window(clinic_id,opens_at,closes_at) VALUES ('nexus-piloto',CURRENT_TIMESTAMP-interval '1 second',CURRENT_TIMESTAMP+interval '299 seconds');")
 with patch.dict(os.environ,env,clear=True),patch('urllib.request.build_opener',return_value=Transport()),patch('socket.create_connection',side_effect=AssertionError('External network forbidden')):
  bad=raw('NEXUS PILOTO');assert request(bad,False)[0]=='403 Forbidden'
  assert query('SELECT count(*) FROM nexus_family_pilot_events')==[(0,)];checks['invalid_signature_no_write']=True
  for text in ('NEXUS PILOTO','1','1','2'):send(text)
  offer=json.loads(query('SELECT offer_snapshot FROM nexus_family_pilot_sessions WHERE contact_digest=%s',(contact,))[0][0])
  assert offer['ttl_seconds']==300;slot=offer['options'][0][0]
  send(p._offer_code(offer,slot,'select',KEY),kind='list_reply')
  assert query('SELECT count(*) FROM nexus_family_pilot_bookings')==[(0,)];checks['selection_does_not_book']=True
  confirmation=send(p._offer_code(offer,slot,'confirm',KEY),kind='button_reply')
  assert query('SELECT count(*) FROM nexus_family_pilot_bookings')==[(1,)];checks['second_decision_one_booking']=True
  assert sends and 'CONFIRMADA' in json.dumps(sends[-1][0]);checks['confirmation_simulated']=True
  n=len(sends);assert request(confirmation)[0]=='200 OK' and len(sends)==n
  assert query('SELECT count(*) FROM nexus_family_pilot_bookings')==[(1,)];checks['replay_no_booking_or_send_duplicate']=True
  provider=sends[-1][1]
  status=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':PHONE},'statuses':[{'id':provider,'recipient_id':PATIENT,'status':'delivered'}]}}]}]}).encode()
  assert request(status)[0]=='200 OK';assert request(status)[0]=='200 OK'
  with psycopg.connect(dsn) as c:
   parsed=p._parse(confirmation,phone_id=PHONE)
   digest=p._digest(KEY,'family_pilot_event',CLINIC,parsed['kind'],parsed['provider_id'],parsed.get('status',''))
   result=receipts.inspect_reply_receipts(c.cursor(),clinic_id=CLINIC,event_digest=digest)
  assert result['delivery_confirmed'];checks['patient_correlated_receipt']=True
  n=len(sends);send('AGENDA',DOCTOR)
  checks['professional_send_blocked_by_existing_policy']=len(sends)==n
  fail_next[0]=True;n=len(sends);uncertain=send('NEXUS PILOTO')
  assert len(sends)==n+1
  parsed=p._parse(uncertain,phone_id=PHONE)
  digest=p._digest(KEY,'family_pilot_event',CLINIC,parsed['kind'],parsed['provider_id'],parsed.get('status',''))
  assert query('SELECT delivery_state FROM nexus_family_pilot_events WHERE event_digest=%s',(digest,))==[('unknown',)]
  assert request(uncertain)[0]=='200 OK' and len(sends)==n+1
  checks['unknown_provider_outcome_not_retried']=True
  checks['commit_visible_before_each_ack']=bool(ack_checks) and all(ack_checks)
 assert all(checks.values())
 print(json.dumps({'checks':checks,'lane':'built_in_fictional_only','google_event':'NOT_RUN','complete_integrated_journey':False},sort_keys=True))

def main():
 cfg=json.loads(Path('/home/lucas/.config/nexus/pilot.json').read_text())
 with ephemeral_database(cfg['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']) as (dsn,database):
  run_journey(dsn,database)
 print(json.dumps({'exclusive_database_removed':True,'persistent_pilot_database_written':False}))
if __name__=='__main__':main()
