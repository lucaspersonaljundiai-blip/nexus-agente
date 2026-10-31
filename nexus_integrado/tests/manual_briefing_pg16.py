"""Explicit disposable PG16 validation. Real SQL/process custody; synthetic outbound."""
import json,time,threading,multiprocessing
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
from unittest.mock import patch
import psycopg
import manual_cancel_pg16 as base
from nexus_adaptacao.family_briefing_pg import FamilyBriefingPG,invalidate_in_transaction,KIND
from nexus_adaptacao import family_doctor_briefing_delivery as delivery
from nexus_adaptacao import family_doctor_briefing_meta as meta
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao.google_create_origin_release import SHARED_OCCUPANCY_LOCK_SQL,occupancy_lock_key
DSN='postgresql://postgres@/nexus_briefing_test?host=/tmp/nexus-briefing-pg16/socket'
base.DSN=DSN
PHONE='5511888888888';DOCTOR=pilot._digest(base.KEY,'family_contact','clinic',PHONE)
def connect():return psycopg.connect(DSN,options='-c statement_timeout=5000 -c lock_timeout=3000')
def now():return datetime.now(timezone.utc)
def cipher():return EnvelopeCipher(NS(active=lambda:('fixture',b'x'*32),get=lambda _:b'x'*32))
def custody():return meta.DoctorBriefingCustodyPG(connect=connect,cipher=cipher(),digest_key=base.KEY,clock=now,enabled=True)
def slow_custody():
    with connect() as c:c.execute('SELECT pg_sleep(10)')
    return custody()
class Authority:
    _binding=()
    def __call__(self,*a):return True
class Case:
    def __init__(self,offset=5,basecase=None):
        self.base=basecase or base.Case();self.base.now=now()-timedelta(minutes=120-offset);self.base.expiry=now()+timedelta(hours=1);self.base.seed()
        config=NS(clinic_id='clinic',practitioner=NS(professional_id='professional'),calendar_id='calendar',unit_id='unit')
        self.provider=NS(connect=connect,_config=lambda *a:(config,None,None),_current_read_authority=Authority())
        self.prep=FamilyBriefingPG(provider=self.provider,clinic='clinic',doctor_digest=DOCTOR,still_active=lambda:True,enabled=True)
        self.proxy=meta.ProcessDoctorCustody(factory=custody,enabled=True)
        with connect() as c:
            c.execute("UPDATE nexus_family_pilot_bookings SET motive=%s,visit_kind=%s,exams='nao',exam_kind=NULL",(next(iter(pilot.MOTIVE.values())),next(iter(pilot.VISIT.values()))))
            base.insert(c,'nexus_family_pilot_contacts',dict(clinic_id='clinic',role='MEDICO',contact_digest=DOCTOR,consent_confirmed=True))
            base.insert(c,'nexus_family_doctor_briefing_policy_v1',dict(clinic_id='clinic',professional_id='professional',doctor_digest=DOCTOR,purpose=meta.PURPOSE,valid_until=now()+timedelta(hours=1),revision=1,approval_ref='fixture'))
            assert c.execute('SELECT authorized,consent_confirmed,template_approved FROM nexus_family_doctor_briefing_policy_v1').fetchone()==(False,False,False)
            env=cipher().seal(meta.PURPOSE,meta.locator('clinic','professional',DOCTOR),json.dumps(dict(clinic='clinic',professional='professional',doctor_digest=DOCTOR,purpose=meta.PURPOSE,phone=PHONE)).encode())
            c.execute('''UPDATE nexus_family_doctor_briefing_policy_v1 SET authorized=TRUE,consent_confirmed=TRUE,recipient_key_id=%s,recipient_nonce=%s,recipient_ciphertext=%s,template_approved=TRUE,template_name='synthetic_template',template_language='pt_BR',template_body=%s,meta_phone_id='1368227223044885',template_components=%s::jsonb''',(*env,meta.BODY,json.dumps([dict(type='BODY',text=meta.BODY)])))
        self.calls=0
    def event(self):
        with connect() as c:return c.execute("SELECT event_digest FROM nexus_family_pilot_events WHERE reply_payload->>'type'=%s",(KIND,)).fetchone()[0]
    def state(self):
        with connect() as c:return c.execute('SELECT delivery_state FROM nexus_family_pilot_events WHERE event_digest=%s',(self.event(),)).fetchone()[0]
    def transport(self,*args,**kw):
        assert self.state()=='attempted';self.calls+=1;return 'wamid.synthetic.briefing'
    def adapter(self,transport=None):return delivery.DoctorBriefingDelivery(preparer=self.prep,resolve_recipient=self.proxy.resolve,transport=transport or self.transport,digest_key=base.KEY,enabled=True)
def ddl():
    base.ddl()
    with psycopg.connect(DSN,autocommit=True) as c:
        for n in ('family_reschedule_integration_v3','family_doctor_briefing_policy_v1','family_doctor_briefing_custody_v1'):
            c.execute((base.ROOT/'nexus_integrado/sql'/ (n+'.sql')).read_text());print('DDL accepted:',n,flush=True)
def checks():
    for minutes in (11,-1):
        c=Case(minutes);assert c.prep.tick()==0
    c=Case();assert c.prep.tick()==1 and c.prep.tick()==0
    for sql in ("UPDATE nexus_family_doctor_briefing_policy_v1 SET template_body='invalid'", "UPDATE nexus_family_doctor_briefing_policy_v1 SET recipient_nonce='x'::bytea"):
        try:
            with connect() as db:db.execute(sql)
        except psycopg.errors.CheckViolation:pass
        else:raise AssertionError('constraint')
    r=c.proxy.resolve('clinic','professional',DOCTOR,meta.PURPOSE);assert c.proxy.template(r).body==meta.BODY
    assert c.adapter().drain_once().state=='accepted' and c.calls==1
    assert c.adapter().deliver(c.event()).state=='reconciliation_required' and c.calls==1
    print('1 DDL/defaults/checks, real spawn encrypted custody, window/dedup, accepted receipt PASS',flush=True)
    c=Case();c.prep.tick()
    with connect() as db:db.execute('UPDATE nexus_family_doctor_briefing_policy_v1 SET authorized=FALSE')
    assert c.adapter().drain_once().state=='reconciliation_required' and c.calls==0
    with connect() as db:db.execute("UPDATE nexus_family_pilot_contacts SET consent_confirmed=FALSE WHERE role='PAI'")
    assert c.prep.tick()==0 and c.state()=='none'
    c=Case();c.prep.tick();cmd=NS(intent=NS(clinic_id='clinic',booking_id='booking',professional_id='professional'))
    try:
        with connect() as db,db.cursor() as cur:
            cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key('clinic','professional'),))
            cur.execute("UPDATE morpheus_changes_v1.bookings SET pending='synthetic-change'")
            invalidate_in_transaction(cur,cmd)
            assert cur.execute('SELECT delivery_state FROM nexus_family_pilot_events WHERE event_digest=%s',(c.event(),)).fetchone()==('none',)
            raise RuntimeError('rollback fixture')
    except RuntimeError:pass
    assert c.state()=='queued'
    with connect() as db,db.cursor() as cur:
        cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key('clinic','professional'),));invalidate_in_transaction(cur,cmd)
    assert c.state()=='none' and c.adapter().deliver(c.event()).state=='reconciliation_required' and c.calls==0
    print('2 policy/consent refusal and shared change invalidator transaction rollback/commit PASS',flush=True)
    c=Case();c.prep.tick()
    def uncertain(*a,**kw):c.calls+=1;return None
    assert c.adapter(uncertain).drain_once().state=='unknown';assert c.adapter(uncertain).drain_once().state=='empty' and c.calls==1
    # Different revision of same booking must not auto-deliver after uncertainty.
    with connect() as db:
        db.execute("INSERT INTO nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text,reply_payload,delivery_state) SELECT clinic_id,%s,sender_digest,reply_text,jsonb_set(reply_payload,'{revision}','1'),'queued' FROM nexus_family_pilot_events WHERE event_digest=%s",('f'*64,c.event()))
    assert c.adapter(uncertain).drain_once().state=='empty' and c.calls==1
    c=Case();c.prep.tick()
    with patch.object(delivery,'bind_accepted_reply',side_effect=RuntimeError('synthetic ledger failure')):assert c.adapter().drain_once().state=='reconciliation_required'
    assert c.state()=='attempted' and c.calls==1;assert c.adapter().drain_once().state=='empty'
    print('3 unknown/revision replay and receipt failure atomic rollback PASS',flush=True)
    for commit_number in (1,2):
        c=Case();c.prep.tick()
        class LostAck:
            def __init__(self):self.raw=connect();self.n=0
            def __getattr__(self,k):return getattr(self.raw,k)
            def commit(self):
                self.raw.commit();self.n+=1
                if self.n==commit_number:raise OSError('synthetic lost commit ACK')
        c.provider.connect=LostAck
        assert c.adapter().deliver(c.event()).state=='reconciliation_required'
        assert c.calls==(commit_number-1) and c.state()==('attempted' if commit_number==1 else 'accepted')
        assert c.adapter().deliver(c.event()).state=='reconciliation_required' and c.calls==commit_number-1
    print('4 real COMMIT with simulated lost ACK before/after transport: no retry PASS',flush=True)
    change_integration()
    concurrency()
    c=Case();c.prep.tick();c.proxy=meta.ProcessDoctorCustody(factory=slow_custody,timeout_seconds=.8,enabled=True)
    assert c.adapter().drain_once().state=='reconciliation_required' and c.calls==0
    assert not multiprocessing.active_children()
    with connect() as db:
        assert db.execute("SELECT count(*) FROM pg_locks WHERE locktype='advisory'").fetchone()==(0,)
    print('6 real PG custody process timeout; no active child/advisory locks PASS',flush=True)
def change_integration():
    c=Case();c.prep.tick();b=c.base
    with connect() as db:
        db.execute("UPDATE nexus_family_pilot_window SET opens_at=clock_timestamp()-interval '1 minute',closes_at=clock_timestamp()+interval '4 minutes'")
    b.engine._briefing_invalidate=invalidate_in_transaction
    b.confirm()
    assert b.run().state=='applied' and c.state()=='none'
    assert c.prep.tick()==0 and c.adapter().deliver(c.event()).state=='reconciliation_required' and c.calls==0
    print('7 actual cancel ingest/claim/finalize invalidates prepared briefing; no delivery PASS',flush=True)
    import manual_reschedule_pg16 as reschedule
    base.DSN=DSN
    for uncertain in (False,True):
        r=reschedule.Case();c=Case(basecase=r);c.prep.tick()
        with connect() as db:
            db.execute("UPDATE nexus_family_pilot_window SET opens_at=clock_timestamp()-interval '1 minute',closes_at=clock_timestamp()+interval '4 minutes'")
        r.engine._briefing_invalidate=invalidate_in_transaction;r.confirm();r.timeout=uncertain
        assert r.run().state==('reconciliation_required' if uncertain else 'applied')
        assert c.state()=='none' and c.prep.tick()==0 and c.calls==0
        if uncertain:assert {h.lane for h in r.holds()}=={'create','change-destination'}
        else:
            with connect() as db:assert db.execute('SELECT revision,starts FROM morpheus_changes_v1.bookings').fetchone()==(1,r.start)
    print('8 actual reschedule success/unknown invalidates old briefing and retains both holds when uncertain PASS',flush=True)

def concurrency():
    c=Case();c.prep.tick();entered=threading.Event();release=threading.Event();result=[];pids=[];errors=[]
    def transport(*a,**kw):
        assert c.state()=='attempted';c.calls+=1;entered.set();assert release.wait(2);return 'wamid.synthetic.concurrent'
    t=threading.Thread(target=lambda:result.append(c.adapter(transport).deliver(c.event())));t.start();assert entered.wait(4)
    assert c.adapter().deliver(c.event()).state=='reconciliation_required' and c.calls==1
    def writer(sql,args=()):
        try:
            with connect() as db:
                pids.append(db.info.backend_pid);db.execute(sql,args)
        except Exception as e:errors.append(type(e).__name__)
    w=threading.Thread(target=writer,args=(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key('clinic','professional'),)))
    p=threading.Thread(target=writer,args=('UPDATE nexus_family_doctor_briefing_policy_v1 SET authorized=FALSE',))
    w.start();p.start();deadline=time.monotonic()+1.5;blocked=False
    while time.monotonic()<deadline:
        with connect() as db:blocked=len(pids)==2 and all(db.execute('SELECT cardinality(pg_blocking_pids(%s))',(pid,)).fetchone()[0]>0 for pid in pids)
        if blocked:break
        time.sleep(.02)
    release.set();t.join(5);w.join(5);p.join(5)
    assert blocked and not errors and not any(x.is_alive() for x in (t,w,p)) and result[0].state=='accepted' and c.calls==1
    print('5 real concurrent delivery/change-lock/policy update: pg_blocking_pids, one attempt PASS',flush=True)
if __name__=='__main__':
    import sys
    if '--resume' not in sys.argv:ddl()
    checks();print('PASS: real PostgreSQL16 and spawn custody; HTTP/authority/config/identity approvals synthetic. No operational validation.',flush=True)
