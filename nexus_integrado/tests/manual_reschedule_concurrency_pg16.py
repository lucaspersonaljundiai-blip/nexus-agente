"""Two real PG sessions contend on production advisory locks; no external HTTP.
Run only against the dedicated disposable database in manual_reschedule_pg16.
"""
import json,time,threading
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
import psycopg
import manual_reschedule_pg16 as fixture
from manual_reschedule_pg16 import base,m
from nexus_adaptacao import pilot_cancel_worker_v3 as worker
from nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate,TestCalendarGrant,HttpResponse,WRITE_SCOPE,WriteIntent,WriteOutcome
from nexus_adaptacao.family_calendar_write_pg import BookingBinding,_encode
from nexus_adaptacao.pilot_occupancy_evidence_v3 import OccupancyV3
from nexus_adaptacao.pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction
from nexus_adaptacao import google_create_origin_release as hook


def other_booking(case):
    """Second fictitious source; trusted command bypasses UI solely for claim exclusion."""
    contact='f'*64;event='b'*64
    with base.connect() as c:
        with c.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute('SELECT * FROM trinity_test_booking_claim');row=cur.fetchone()
        data=json.loads(row['confirmation_json'])
        start=case.now+timedelta(hours=3,minutes=30);end=start+timedelta(hours=1)
        i=WriteIntent('clinic','calendar','professional','unit','booking2','create2','create',start,end)
        offer=m._json(dict(clinic='clinic',contact=contact,v=1,id='B'*32))
        binding=BookingBinding(i,'slot2',contact,event,m._sha(offer),'revision','evidence')
        data.update(patient_ref=contact,confirmation_ref=event,booking_id='booking2',operation_id='create2',
            slot_id='slot2',idempotency_key='idempotency2',start=hook._instant(start),end=hook._instant(end))
        ev=OccupancyV3('clinic','professional','calendar','unit','service','booking2','buffer-policy',start,end,60,120)
        row.update(booking_id='booking2',confirmation_json=m._json(data),confirmation_ref=event,starts_at=start,ends_at=end,
            event_id=i.event_id,slot_key='idempotency2',occupancy_digest=ev.occupancy_digest())
        base.insert(c,'nexus_family_pilot_contacts',dict(clinic_id='clinic',role='ESPOSA',contact_digest=contact,consent_confirmed=True))
        base.insert(c,'nexus_family_pilot_events',dict(clinic_id='clinic',event_digest=event,sender_digest=contact,reply_text='',delivery_state='none'))
        base.insert(c,'nexus_family_pilot_bookings',dict(clinic_id='clinic',slot_id='slot2',contact_digest=contact,role='ESPOSA',motive='test',visit_kind='test',exams='test',confirmation_event_digest=event,confirmation_offer_snapshot=offer))
        base.insert(c,'nexus_family_calendar_writes',dict(clinic_id='clinic',operation_id=i.operation_id,booking_id=i.booking_id,slot_id='slot2',contact_digest=contact,
            source_event_digest=event,binding_json=_encode(binding),fingerprint=i.fingerprint,state='applied',revision=1,attempted_at=case.now,event_id=i.event_id,etag='"etag"'))
        base.insert(c,'trinity_test_booking_claim',row)
        with c.cursor() as cur:
            case.scope.begin(cur);m.stage_initial_booking(cur,binding,WriteOutcome('applied','created',i.event_id,'"etag"'))
        raw=c.execute("SELECT origin_claim_reference FROM morpheus_changes_v1.bookings WHERE booking='booking2'").fetchone()[0]
    from nexus_adaptacao.google_shared_occupancy_projection import _decode
    ref=_decode(hook.CreateOriginClaimReferenceV1,raw)
    target=replace(ev,start=case.start,end=case.start+timedelta(hours=1))
    intent=replace(i,operation_id='move2',operation='reschedule',start=target.start,end=target.end,expected_etag='"etag"')
    return worker.CancelCommand(ref,intent,event,'e'*64,target)


def race(destination=False):
    case=fixture.Case();case.seed();case.confirm()
    rival_command=other_booking(case) if destination else None
    staged=threading.Event();release=threading.Event();rival_done=threading.Event()
    pids={};results={};errors=[];http=[];timeline=[]
    def connect():
        name=threading.current_thread().name
        conn=psycopg.connect(base.DSN,application_name='nexus-race-'+name,
            options='-c statement_timeout=12000 -c lock_timeout=10000')
        pids[name]=conn.info.backend_pid
        return conn
    case.engine.provider.connect=connect
    original=worker.stage_first_cancel_claim_v3_in_transaction
    def stage(cur,**kw):
        result=original(cur,**kw)
        if threading.current_thread().name=='writer-a':
            timeline.append('A staged claim+pending, uncommitted; common advisory lock held')
            staged.set()
            if not release.wait(8):raise AssertionError('Observer did not release writer A')
        return result
    factory=case.engine.factory
    class Factory:
        _authority=factory._authority
        _can_execute=staticmethod(lambda:True)
        check_ready=factory.check_ready
        def __call__(self,cmd,guard):
            # Claim has committed; allow B to observe it before A sends PATCH.
            if not rival_done.wait(8):raise AssertionError('Rival did not finish')
            i=cmd.intent
            def transport(req):
                http.append((threading.current_thread().name,req.method))
                with base.connect() as c:
                    assert c.execute("SELECT state FROM morpheus_changes_v1.operations WHERE operation_id=%s",(i.operation_id,)).fetchone()==('claimed',)
                moving=req.method=='PATCH'
                if moving:assert req.headers['If-Match']=='"etag"'
                return HttpResponse(200,dict(id=i.event_id,etag='"new"' if moving else '"etag"',status='confirmed',summary='NEXUS - TESTE FICTICIO',
                    start={'dateTime':(i.start if moving else case.now+timedelta(hours=2)).isoformat()},
                    end={'dateTime':(i.end if moving else case.now+timedelta(hours=3)).isoformat()},
                    extendedProperties={'private':dict(nexusOwner=i.owner,**({'nexusIntent':i.fingerprint} if moving else {}))}))
            grant=TestCalendarGrant('clinic','calendar','professional','unit',case.expiry,'fictional-access-token-only',(WRITE_SCOPE,),True)
            return CalendarWriteCandidate(grant,transport=transport,clock=lambda:datetime.now(timezone.utc),prewrite_check=guard)
    case.engine.factory=Factory()
    @contextmanager
    def trusted_test_authority(command):
        yield lambda cur,cmd,phase:cmd==rival_command
    def forbidden(*args):raise AssertionError('Losing destination writer must not reach HTTP/outbox')
    rival=worker.PilotCancelWorkerV3(connect=connect,authority=trusted_test_authority,
        candidate_factory=forbidden,stage_notice=forbidden,enabled=True)
    def run(name):
        try:
            results[name]=(rival.run_once(rival_command) if name=='writer-b' and destination else
                case.engine.run_once(clinic='clinic',contact=base.CONTACT,operation=case.op))
            timeline.append(name+' returned '+results[name].state)
        except BaseException as exc:errors.append((name,repr(exc)))
        finally:
            if name=='writer-b':rival_done.set()
    a=threading.Thread(target=run,args=('writer-a',),name='writer-a')
    b=threading.Thread(target=run,args=('writer-b',),name='writer-b')
    with patch.object(worker,'stage_first_cancel_claim_v3_in_transaction',stage):
        a.start()
        try:
            assert staged.wait(8),'A did not stage'
            b.start()
            blocked=False;deadline=time.monotonic()+5
            with base.connect() as observer:
                while time.monotonic()<deadline:
                    if 'writer-b' in pids:
                        row=observer.execute('SELECT pg_blocking_pids(%s)',(pids['writer-b'],)).fetchone()
                        if pids['writer-a'] in row[0]:
                            blocked=True;break
                    time.sleep(.01)
                assert blocked,('No actual PG blocking observed',pids,errors)
                # Uncommitted claim/pending remains invisible to a separate connection.
                assert observer.execute('SELECT count(*) FROM morpheus_changes_v1.operations').fetchone()==(0,)
                assert observer.execute('SELECT count(*) FROM morpheus_changes_v1.bookings WHERE pending IS NOT NULL').fetchone()==(0,)
            timeline.append(f'Observer: B pid={pids["writer-b"]} blocked by A pid={pids["writer-a"]}; uncommitted rows invisible')
        finally:
            release.set();a.join(15)
            if b.ident:b.join(15)
    assert not a.is_alive() and not b.is_alive(), 'Thread failed to finish'
    assert not errors,errors
    assert results['writer-a']==m.CancelProgress('applied',True,True),results
    assert results['writer-b']==m.CancelProgress('reconciliation_required',False),results
    assert http==[('writer-a','GET'),('writer-a','PATCH')],http
    with base.connect() as c:
        assert c.execute('SELECT state FROM morpheus_changes_v1.operations').fetchall()==[('applied',)]
        assert c.execute('SELECT count(*) FROM morpheus_changes_v1.applied_events').fetchone()==(1,)
        assert c.execute("SELECT count(*) FROM nexus_family_pilot_events WHERE delivery_state='queued' AND reply_text LIKE 'Remarcacao%'").fetchone()==(1,)
        if destination:
            assert c.execute("SELECT active,pending,revision FROM morpheus_changes_v1.bookings WHERE booking='booking2'").fetchone()==(True,None,0)
            assert c.execute("SELECT occupancy_state FROM trinity_test_booking_claim WHERE booking_id='booking2'").fetchone()==('held',)
            assert c.execute('SELECT reply_text,delivery_state FROM nexus_family_pilot_events WHERE event_digest=%s',('b'*64,)).fetchone()==('','none')
        with c.cursor() as cur:
            holds=read_occupancy_v3_in_transaction(cur,clinic_id='clinic',professional_id='professional',enabled=True)
        assert len(holds)==(2 if destination else 1)
    print(('DESTINATION' if destination else 'SAME RESERVATION')+': PASS',flush=True)
    for event in timeline:print('  '+event,flush=True)
    print('  Only A GET/PATCH; one applied event and confirmation; loser has no success/HTTP and retains source.',flush=True)

if __name__=='__main__':
    base.ddl()
    with psycopg.connect(base.DSN,autocommit=True) as c:
        c.execute((base.ROOT/'nexus_integrado/sql/family_reschedule_integration_v3.sql').read_text())
    race();race(destination=True)
    print('LIMITS: real concurrent PG sessions/advisory locks/SQL, synthetic HTTP/READ/config/authority; destination rival uses trusted command directly to isolate claim exclusion. No external writer coordination proof.',flush=True)
