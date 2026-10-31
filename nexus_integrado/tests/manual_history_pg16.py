"""Dedicated disposable PG16 only; signed fixtures, no external READ or sender.
Run once against empty nexus_history_test on private socket; no runtime bootstrap.
"""
import json,hmac,hashlib,threading,time
from datetime import datetime,timedelta,timezone
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import patch
import psycopg
import manual_cancel_pg16 as base
from nexus_adaptacao import patient_history_ingest_pg as ing
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import family_preferences_pg as pref
from nexus_adaptacao.family_calendar_write_pg import _decode
from nexus_adaptacao.family_doctor_menu_pg import DoctorMenuBinding,FamilyDoctorMenuPG
from nexus_adaptacao.scoped_history_pg import ScopedHistoryPG,UNAVAILABLE
DSN='postgresql://postgres@/nexus_history_test?host=/tmp/nexus-history-pg16/socket'
base.DSN=DSN
connect=base.connect
DOCTOR_SENDER='5511888888888'
DOCTOR=pilot._digest(base.KEY,'family_contact','clinic',DOCTOR_SENDER)

def raw(body='RELATO motivo_informado: relato sintetico',identity='wamid.history.synthetic'):
    return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':base.PHONE},'messages':[{'from':base.SENDER,'id':identity,'type':'text','text':{'body':body}}]}}]}]}).encode()
def send(adapter,body='RELATO motivo_informado: relato sintetico',identity='wamid.history.synthetic'):
    data=raw(body,identity)
    return adapter.ingest(data,signature='sha256='+hmac.new(base.SECRET,data,hashlib.sha256).hexdigest(),app_secret=base.SECRET,clinic_id='clinic',digest_key=base.KEY,test_phone_number_id=base.PHONE)
def ddl():
    base.ddl()
    with psycopg.connect(DSN,autocommit=True) as c:
        for name in ('family_reschedule_integration_v3','scoped_history_read_v1','patient_history_report_v1','history_titular_binding_v1'):
            c.execute((base.ROOT/'nexus_integrado/sql'/ (name+'.sql')).read_text());print('DDL accepted:',name,flush=True)
def setup():
    case=base.Case();case.seed()
    config=NS(clinic_id='clinic',practitioner=NS(professional_id='professional'),calendar_id='calendar',unit_id='unit')
    case.engine.provider._config=lambda *a:(config,None,None)
    class Read:
        _binding=()
        def __call__(self,*a):return True
    case.engine.provider._current_read_authority=Read()
    adapter=ing.PatientHistoryIngestPG(provider=case.engine.provider,clinic='clinic',professional='professional',still_active=lambda:True,enabled=True)
    now=datetime.now(timezone.utc)
    with connect() as c:
        base.insert(c,'nexus_family_pilot_contacts',dict(clinic_id='clinic',role='MEDICO',contact_digest=DOCTOR,consent_confirmed=True))
        base.insert(c,'nexus_history_patients_v1',dict(clinic_id='clinic',patient_ref='patient',contact_digest=base.CONTACT,association_ref='synthetic-verified-association',verified=True))
        base.insert(c,'nexus_history_appointments_v1',dict(clinic_id='clinic',professional_id='professional',patient_ref='patient',appointment_ref='appointment',booking_id='booking'))
        grant=dict(clinic_id='clinic',professional_id='professional',patient_ref='patient',purpose='professional_history_read',fields=['motivo_informado'],consent_ref='synthetic-consent',revision=1,valid_from=now-timedelta(minutes=1),valid_until=now+timedelta(hours=1),authorized=True,consent_confirmed=True)
        base.insert(c,'nexus_history_access_v1',dict(grant,doctor_digest=DOCTOR,assignment_ref='synthetic-assignment'))
        grant.update(purpose='patient_history_report')
        base.insert(c,'nexus_history_titular_v1',dict(grant,contact_digest=base.CONTACT,appointment_ref='appointment',identity_ref='synthetic-identity',evidence_digest='e'*64,verifier_ref='synthetic-verifier',verification_method='reviewed_external_identity'))
        assert c.execute('SELECT titular_verified FROM nexus_history_titular_v1').fetchone()==(False,)
        c.execute('UPDATE nexus_history_titular_v1 SET titular_verified=TRUE')
    menu=FamilyDoctorMenuPG(binding=DoctorMenuBinding('clinic','professional',DOCTOR),agenda=case.engine,still_active=lambda:True,enabled=True)
    menu._history=ScopedHistoryPG(binding=menu.binding,still_active=menu.active,enabled=True)
    return case,adapter,menu

def turn(menu,cur,text,kind='button_reply',contact=DOCTOR):
    plan={};body=menu.turn(cur,clinic='clinic',contact=contact,text=text,input_kind=kind,digest_key=base.KEY,reply_plan=plan);return body,plan

def checks():
    case,adapter,menu=setup()
    assert send(adapter)['new'] and not send(adapter)['new']
    with connect() as c,c.cursor() as cur:
        assert len(turn(menu,cur,'MENU','text')[1]['interactive']['action']['buttons'])==3
        choices=menu._history._choices(cur);assert len(choices)==1
        token=menu.code(base.KEY,'history:'+choices[0][0])
        body,_=turn(menu,cur,token);assert 'relato sintetico' in body and 'paciente' in body
        assert turn(menu,cur,token)[0]==body
        assert 'Escolha' in turn(menu,cur,menu.code(base.KEY,'history'))[0]
        assert cur.execute('SELECT count(*) FROM nexus_history_entries_v1').fetchone()==(1,)
    for sql in ('UPDATE nexus_history_titular_v1 SET titular_verified=FALSE','UPDATE nexus_history_patients_v1 SET verified=FALSE',"UPDATE nexus_family_pilot_contacts SET consent_confirmed=FALSE WHERE role='PAI'"):
        with connect() as c:c.execute(sql)
        try:send(adapter,identity='wamid.history.denied')
        except PermissionError:pass
        else:raise AssertionError('revocation must deny')
        with connect() as c:
            c.execute('UPDATE nexus_history_titular_v1 SET titular_verified=TRUE');c.execute('UPDATE nexus_history_patients_v1 SET verified=TRUE');c.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=TRUE')
    try:send(adapter,body='RELATO motivo_informado: changed')
    except PermissionError:pass
    else:raise AssertionError('divergent replay')
    with connect() as c,c.cursor() as cur:
        cur.execute('UPDATE nexus_history_access_v1 SET revision=2')
        assert turn(menu,cur,token)[0]==UNAVAILABLE
        try:turn(menu,cur,'MENU','text',contact=base.CONTACT)
        except PermissionError:pass
        else:raise AssertionError('patient menu access')
        current_token=menu.code(base.KEY,'history:'+menu._history._choices(cur)[0][0])
        cur.execute('ALTER TABLE nexus_history_entries_v1 RENAME TO temporarily_missing')
        assert turn(menu,cur,current_token)[0]==UNAVAILABLE
        assert cur.execute('SELECT 1').fetchone()==(1,)
        cur.execute('ALTER TABLE temporarily_missing RENAME TO nexus_history_entries_v1')
    print('1 signed ingest, explicit titular, SQL menu/history, replay, revocation, stale choice, missing-source SAVEPOINT PASS',flush=True)
    # Atomic rollback after staging source event: injected final active check fails.
    states=iter([True,False]);adapter.active=lambda:next(states)
    try:send(adapter,identity='wamid.history.rollback')
    except PermissionError:pass
    else:raise AssertionError('rollback')
    adapter.active=lambda:True
    with connect() as c:
        assert c.execute('SELECT count(*) FROM nexus_history_entries_v1').fetchone()==(1,)
        assert c.execute('SELECT count(*) FROM nexus_family_pilot_events').fetchone()==(2,)
    print('2 source event + report atomic rollback PASS',flush=True)
    # Two real connections: first writer pauses while holding transaction locks;
    # second waits, then replays exact committed event. Observe actual PG blockers.
    entered=threading.Event();release=threading.Event();results=[];errors=[]
    original=adapter.identity.resolve_in_transaction
    def paused(cur,*a,**kw):
        result=original(cur,*a,**kw)
        if threading.current_thread().name=='writer1' and not entered.is_set():entered.set();assert release.wait(5)
        return result
    adapter.identity.resolve_in_transaction=paused
    def writer():
        try:results.append(send(adapter,identity='wamid.history.concurrent')['new'])
        except Exception as e:errors.append(type(e).__name__)
    t1=threading.Thread(target=writer,name='writer1');t2=threading.Thread(target=writer,name='writer2')
    t1.start();assert entered.wait(3);t2.start()
    try:
        deadline=time.monotonic()+3;blocked=False
        while time.monotonic()<deadline:
            with connect() as c:blocked=c.execute("SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE datname=current_database() AND cardinality(pg_blocking_pids(pid))>0)").fetchone()[0]
            if blocked:break
            time.sleep(.03)
        assert blocked
    finally:release.set();t1.join(5);t2.join(5)
    assert not errors and sorted(results)==[False,True] and not t1.is_alive() and not t2.is_alive()
    # A live menu read holds consent FOR SHARE until commit; revoker must wait.
    reader=connect();cur=reader.cursor();turn(menu,cur,'MENU','text');revoked=threading.Event();err=[]
    def revoke():
        try:
            with connect() as c:c.execute("UPDATE nexus_family_pilot_contacts SET consent_confirmed=FALSE WHERE role='MEDICO'")
            revoked.set()
        except Exception as e:err.append(type(e).__name__)
    thread=threading.Thread(target=revoke);thread.start()
    try:
        deadline=time.monotonic()+3;blocked=False
        while time.monotonic()<deadline:
            with connect() as c:blocked=c.execute("SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE cardinality(pg_blocking_pids(pid))>0)").fetchone()[0]
            if blocked:break
            time.sleep(.03)
        assert blocked and not revoked.is_set()
    finally:reader.commit();cur.close();reader.close();thread.join(5)
    assert revoked.is_set() and not err
    with connect() as c,c.cursor() as cur:
        try:turn(menu,cur,'MENU','text')
        except PermissionError:pass
        else:raise AssertionError('doctor revoke')
    print('3 real interleaving writers (one insert/one replay), menu read versus revocation pg_blocking_pids PASS',flush=True)
    # Existing preference functions with real locked session, synthetic scoped READ.
    with connect() as c:
        binding=_decode(c.execute('SELECT binding_json FROM nexus_family_calendar_writes').fetchone()[0])
    template=replace(binding,source_event_digest='0'*64,offer_sha256='0'*64)
    scope=NS(options=lambda cur:(('Synthetic slot',template),),check=lambda *a:True)
    with connect() as c,c.cursor() as cur:
        session=pilot._get_session(cur,'clinic',base.CONTACT);plan={}
        pref.prompt(cur,'clinic',base.CONTACT,session,calendar=scope,ttl=60,key=base.KEY,plan=plan)
        assert session['stage']=='preference_kind';offer=json.loads(session['offer_snapshot']);assert 'calendar_bindings' not in offer
        pref.turn(cur,'clinic',base.CONTACT,session,pilot._offer_code(offer,'day','select',base.KEY),'button_reply',calendar=scope,ttl=60,key=base.KEY,plan=plan)
        offer=json.loads(session['offer_snapshot']);day=offer['options'][0][0]
        pref.turn(cur,'clinic',base.CONTACT,session,pilot._offer_code(offer,day,'select',base.KEY),'button_reply',calendar=scope,ttl=60,key=base.KEY,plan=plan)
        assert json.loads(session['offer_snapshot'])['preference']==dict(mode='day',value=day)
        assert cur.execute('SELECT count(*) FROM morpheus_changes_v1.operations').fetchone()==(0,)
    with connect() as c:before=c.execute('SELECT stage,offer_snapshot FROM nexus_family_pilot_sessions').fetchone()
    try:
        with connect() as c,c.cursor() as cur:
            session=pilot._get_session(cur,'clinic',base.CONTACT)
            pref.prompt(cur,'clinic',base.CONTACT,session,calendar=scope,ttl=60,key=base.KEY,plan={})
            raise RuntimeError('synthetic event failure')
    except RuntimeError:pass
    with connect() as c:assert c.execute('SELECT stage,offer_snapshot FROM nexus_family_pilot_sessions').fetchone()==before
    print('4 preference question/day/filter SQL session and rollback, no new reservation PASS',flush=True)
def preference_ingest_checks():
    case=base.Case();case.seed();case.composition._preference_enabled=True
    with connect() as c:
        template=replace(_decode(c.execute('SELECT binding_json FROM nexus_family_calendar_writes').fetchone()[0]),source_event_digest='0'*64,offer_sha256='0'*64)
        c.execute("UPDATE nexus_family_pilot_sessions SET stage='exams',motive=%s,visit_kind=%s",(next(iter(pilot.MOTIVE.values())),next(iter(pilot.VISIT.values()))))
    case.scope.options=lambda cur:(('Synthetic slot',template),)
    case.scope.check=lambda *a:True
    case.scope.record_selection=lambda *a:None  # protected READ selection is synthetic; persistence under test is session/event
    def offer():
        with connect() as c:return json.loads(c.execute('SELECT offer_snapshot FROM nexus_family_pilot_sessions').fetchone()[0])
    case.ingest('2','wamid.preference.start');initial=offer()
    assert not case.ingest('2','wamid.preference.start')['new'] and offer()==initial
    case.ingest(pilot._offer_code(initial,'any','select',base.KEY),'wamid.preference.any',True)
    o=offer();case.ingest(pilot._offer_code(o,'slot','select',base.KEY),'wamid.preference.select',True)
    old=pilot._offer_code(offer(),'slot','confirm',base.KEY)
    # First real transaction changes preference while second waits on same lock.
    owner=connect();cur=owner.cursor();case.scope.begin(cur)
    session=pilot._get_session(cur,'clinic',base.CONTACT)
    pref.prompt(cur,'clinic',base.CONTACT,session,calendar=case.scope,ttl=60,key=base.KEY,plan={})
    results=[];errors=[]
    def confirm():
        try:results.append(case.ingest(old,'wamid.preference.stale',True))
        except Exception as e:errors.append(type(e).__name__)
    thread=threading.Thread(target=confirm);thread.start()
    try:
        deadline=time.monotonic()+3;blocked=False
        while time.monotonic()<deadline:
            with connect() as c:blocked=c.execute("SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE cardinality(pg_blocking_pids(pid))>0)").fetchone()[0]
            if blocked:break
            time.sleep(.03)
        assert blocked
    finally:owner.commit();cur.close();owner.close();thread.join(5)
    assert not errors and len(results)==1 and '_private_staged' not in results[0]
    with connect() as c:
        assert c.execute('SELECT stage FROM nexus_family_pilot_sessions').fetchone()==('preference_kind',)
        assert c.execute('SELECT count(*) FROM nexus_family_calendar_writes').fetchone()==(1,)
        assert c.execute('SELECT count(*) FROM morpheus_changes_v1.operations').fetchone()==(0,)
    print('5 actual preference ingest dedup + real concurrent change/stale confirmation: no second booking or claim PASS',flush=True)

def doctor_ingest_checks():
    from contextlib import contextmanager
    case,adapter,menu=setup();case.composition._doctor_menu=menu
    @contextmanager
    def scoped_provider(self,clinic,contact):
        assert clinic=='clinic' and contact==DOCTOR
        yield case.scope
    def receive(identity):
        data=json.loads(raw('MENU',identity));data['entry'][0]['changes'][0]['value']['messages'][0]['from']=DOCTOR_SENDER
        payload=json.dumps(data).encode()
        signature='sha256='+hmac.new(base.SECRET,payload,hashlib.sha256).hexdigest()
        base.inspect_signed_webhook(payload,signature,app_secret=base.SECRET,clinic_phone_ids={'clinic':base.PHONE})
        with patch.object(type(case.engine.provider),'__call__',scoped_provider),patch('nexus_adaptacao.google_service_scram_pg.connect_service',side_effect=lambda *a,**kw:connect()):
            return case.composition.ingest(payload,clinic_id='clinic',digest_key=base.KEY,test_phone_number_id=base.PHONE,dsn=DSN,offer_ttl_seconds=60)
    result=receive('wamid.doctor.menu');assert result['new'];assert not receive('wamid.doctor.menu')['new']
    with connect() as c:
        assert c.execute('SELECT reply_payload IS NOT NULL FROM nexus_family_pilot_events WHERE event_digest=%s',(result['event_digest'],)).fetchone()==(True,)
        c.execute("CREATE FUNCTION fail_menu_fixture() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic outbox failure'; END $$")
        c.execute('CREATE TRIGGER fail_menu_fixture BEFORE INSERT ON nexus_family_pilot_events FOR EACH ROW EXECUTE FUNCTION fail_menu_fixture()')
        before=c.execute('SELECT count(*) FROM nexus_family_pilot_events').fetchone()
    try:
        try:receive('wamid.doctor.rollback')
        except psycopg.Error:pass
        else:raise AssertionError('outbox error')
        with connect() as c:assert c.execute('SELECT count(*) FROM nexus_family_pilot_events').fetchone()==before
    finally:
        with connect() as c:
            c.execute('DROP TRIGGER fail_menu_fixture ON nexus_family_pilot_events');c.execute('DROP FUNCTION fail_menu_fixture()')
    print('6 actual doctor menu ingest/outbox dedup and failed event transaction PASS',flush=True)

if __name__=='__main__':ddl();checks();preference_ingest_checks();doctor_ingest_checks();print('PASS real PostgreSQL16; identity/READ fixtures; no outbound transports',flush=True)
