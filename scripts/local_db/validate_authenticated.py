"""Opt-in local acceptance. Fixed DB, real SCRAM/TLS runtime login; synthetic rows only.
Run as local maintenance owner (root) to seed/clean the foreign fixture using peer postgres.
Runtime checks use only the existing private DSN, never SET ROLE. No provider calls.
"""
import json,subprocess,threading,uuid
from pathlib import Path
from urllib.parse import urlsplit
import psycopg
DB='nexus_pilot_local';ROLE='nexus_pilot_runtime_v1';CLINIC='nexus-piloto'
def admin(query):
 r=subprocess.run(['runuser','-u','postgres','--','psql','-X','-q','-At','-v','ON_ERROR_STOP=1','-d',DB],input=query,text=True,capture_output=True)
 if r.returncode:raise RuntimeError('Synthetic fixture administration failed')
 return r.stdout.strip()
def main():
 cfg=json.loads(Path('/home/lucas/.config/nexus/pilot.json').read_text());dsn=cfg['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']
 u=urlsplit(dsn);assert u.hostname=='127.0.0.1' and u.path=='/'+DB and u.username==ROLE
 token='localcheck-'+uuid.uuid4().hex;foreign='foreign-'+token;results={}
 def connect():
  c=psycopg.connect(dsn,connect_timeout=5,options='-c statement_timeout=10000 -c lock_timeout=5000')
  assert c.execute("SELECT current_database(),current_user,session_user,(SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())").fetchone()==(DB,ROLE,ROLE,True)
  c.rollback();return c
 def booking(c,clinic,slot,contact):
  return c.execute("INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES (%s,%s,%s,'PAI','synthetic','first','no') ON CONFLICT DO NOTHING",(clinic,slot,contact)).rowcount
 try:
  assert admin("SELECT count(*) FROM nexus_family_pilot_bookings WHERE slot_id='"+token+"';")=='0'
  admin("INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES ('"+foreign+"','"+token+"','"+token+"','PAI','synthetic','first','no');")
  with connect() as c:
   results['authenticated_identity_tls']=True
   assert c.execute('SELECT count(*) FROM nexus_family_pilot_bookings WHERE clinic_id=%s',(foreign,)).fetchone()==(0,)
   results['foreign_read_hidden']=True
   assert booking(c,CLINIC,token,token)==1
   assert booking(c,CLINIC,token,token)==0
   results['own_insert_and_retry']=True
   try:
    with c.transaction():booking(c,foreign,token+'-bad',token+'-bad')
   except psycopg.errors.InsufficientPrivilege:results['foreign_insert_denied']=True
   else:raise AssertionError('foreign insert allowed')
   c.execute("INSERT INTO nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text) VALUES (%s,%s,%s,'synthetic')",(CLINIC,token,token))
   assert c.execute("UPDATE nexus_family_pilot_events SET delivery_state='none' WHERE clinic_id=%s AND event_digest=%s",(CLINIC,token)).rowcount==1
   assert c.execute("UPDATE nexus_family_pilot_events SET delivery_state='none' WHERE clinic_id=%s",(foreign,)).rowcount==0
   results['own_update_and_foreign_update']=True
   try:
    with c.transaction():c.execute("UPDATE nexus_family_pilot_events SET delivery_state='invalid' WHERE event_digest=%s",(token,))
   except psycopg.errors.CheckViolation:pass
   else:raise AssertionError('check accepted')
   assert c.execute('SELECT delivery_state FROM nexus_family_pilot_events WHERE event_digest=%s',(token,)).fetchone()==('none',)
   results['failed_statement_preserves_prior_work']=True
   c.rollback()
  assert admin("SELECT count(*) FROM nexus_family_pilot_bookings WHERE clinic_id='nexus-piloto' AND slot_id='"+token+"';")=='0'
  results['rollback_removes_synthetic_write']=True
  barrier=threading.Barrier(2);counts=[];errors=[]
  def race(i):
   try:
    with connect() as c:
     barrier.wait(timeout=10);counts.append(booking(c,CLINIC,token,token+str(i)))
   except Exception as e:errors.append(type(e).__name__)
  ts=[threading.Thread(target=race,args=(i,)) for i in (1,2)]
  for t in ts:t.start()
  for t in ts:t.join(15)
  assert not errors and sorted(counts)==[0,1] and not any(t.is_alive() for t in ts)
  assert admin("SELECT count(*) FROM nexus_family_pilot_bookings WHERE clinic_id='nexus-piloto' AND slot_id='"+token+"';")=='1'
  results['concurrent_authenticated_one_booking']=True
 finally:
  admin("DELETE FROM nexus_family_pilot_bookings WHERE slot_id='"+token+"' AND clinic_id IN ('nexus-piloto','"+foreign+"');")
  assert admin("SELECT count(*) FROM nexus_family_pilot_bookings WHERE slot_id='"+token+"';")=='0'
 print(json.dumps({'checks':results,'pass':all(results.values()),'synthetic_cleanup':True},sort_keys=True))
if __name__=='__main__':main()
