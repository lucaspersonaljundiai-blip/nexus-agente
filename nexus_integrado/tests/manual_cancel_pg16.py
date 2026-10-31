"""Explicit isolated PG16 acceptance script, never discovered by unittest.
Requires the dedicated disposable socket below. No provider network or sender.
Real SQL/transactions/ingest/stages; injected provider scope and policy are test doubles.
"""
import ast, json, hashlib, hmac
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
from unittest.mock import patch
import psycopg
from nexus_adaptacao import family_cancel_integration_pg as m
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import google_create_origin_release as hook
from nexus_adaptacao.family_calendar_write_pg import BookingBinding,_encode,FamilyCalendarWritePG
from nexus_adaptacao.family_calendar_pilot_composition import FamilyCalendarPilotComposition
from nexus_adaptacao.pilot_occupancy_evidence_v3 import OccupancyV3
from nexus_adaptacao.calendar_write_candidate import WriteIntent,WriteOutcome,TestCalendarGrant,CalendarWriteCandidate,HttpResponse,WRITE_SCOPE
from nexus_adaptacao.integration_envelope import inspect_signed_webhook
from nexus_adaptacao.family_cancel_notice_pg import FamilyCancelNoticePG

ROOT=Path(__file__).resolve().parents[2]
DSN='postgresql://postgres@/nexus_cancel_test?host=/tmp/nexus-cancel-pg16/socket'
KEY=b'fictional-local-digest-key-1234567890'; SECRET=b'fictional-local-meta-secret-1234567890'
PHONE=pilot.TEST_NUMBER; SENDER='5511999999999'
CONTACT=pilot._digest(KEY,'family_contact','clinic',SENDER)

def connect():
    return psycopg.connect(DSN,options='-c statement_timeout=5000 -c lock_timeout=2000')

def literal(module,name):
    tree=ast.parse((ROOT/'nexus_integrado/nexus_adaptacao'/module).read_text())
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id==name for t in n.targets))

def ddl():
    with connect() as c:
        assert c.execute('SHOW server_version').fetchone()[0].startswith('16.')
        assert c.execute('SHOW listen_addresses').fetchone()==('',)
        assert c.execute("SELECT to_regclass('public.nexus_family_pilot_events')").fetchone()==(None,), 'Dedicated DB must be empty'
    definitions=[literal('family_contacts_pg.py','_SCHEMA')]
    definitions += [literal('family_pilot_pg.py',n) for n in ('_SESSION_SQL','_BOOKING_SQL','_EVENTS_SQL','_META_STATUS_SQL')]
    definitions += [literal('family_pilot_window.py',n) for n in ('_WINDOW_DDL','_AUDIT_DDL')]
    definitions += list(literal('family_pilot_receipts.py','_SCHEMA'))
    definitions += [literal('google_write_policy_pg.py','SCHEMA_SQL')]
    files=['sql/trinity_test_booking_claim.sql']+['nexus_integrado/sql/'+n+'.sql' for n in (
      'trinity_test_booking_claim_confirmed_v2','trinity_test_booking_claim_origin_release_v1',
      'pilot_shared_create_occupancy_v3','morpheus_changes_base_extracted','morpheus_changes_occupancy_v2',
      'family_confirmation_provenance_v1','family_calendar_write_v1','family_calendar_availability_v1',
      'family_calendar_audit_outcomes_v1','family_cancel_integration_v3')]
    # Each migration retains its own explicit transaction; no operational bootstrap.
    with psycopg.connect(DSN,autocommit=True) as c:
        for sql in definitions:c.execute(sql)
        for name in files:
            c.execute((ROOT/name).read_text());print('DDL accepted:',name,flush=True)
        names=c.execute("SELECT conname FROM pg_constraint WHERE conname IN ('family_event_sender_identity','bookings_occupancy_v2_shape','operations_occupancy_v2_shape','create_origin_release_v1_shape')").fetchall()
        assert len(names)==4
        assert c.execute("SELECT count(*) FROM pg_constraint WHERE conrelid='nexus_family_cancel_confirmations'::regclass AND contype='f' AND condeferrable AND condeferred").fetchone()==(2,)
    print('DDL/catalog: PASS (actual PostgreSQL)',flush=True)

def insert(cur,table,values):
    cur.execute('INSERT INTO '+table+' ('+','.join(values)+') VALUES ('+','.join('%s' for _ in values)+')',tuple(values.values()))

def state():
    with connect() as c:
        return (c.execute('SELECT state FROM morpheus_changes_v1.operations').fetchall(),
                c.execute('SELECT active,pending,revision FROM morpheus_changes_v1.bookings').fetchone(),
                c.execute('SELECT count(*) FROM morpheus_changes_v1.applied_events').fetchone()[0],
                c.execute('SELECT occupancy_state,occupancy_revision FROM trinity_test_booking_claim').fetchone(),
                c.execute("SELECT delivery_state FROM nexus_family_pilot_events WHERE event_digest=(SELECT confirmation_event FROM nexus_family_cancel_confirmations)").fetchone())

class Case:
    def __init__(self):
        self.now=datetime.now(timezone.utc);self.http=[];self.cancel=True;self.fail=False
        self.expiry=self.now+timedelta(hours=1)
        self.scope=NS(begin=lambda cur:cur.execute(hook.SHARED_OCCUPANCY_LOCK_SQL,(hook.occupancy_lock_key('clinic','professional'),)))
        owner=self
        class Provider:
            connect=staticmethod(connect)
            def _config(self,cur,clinic):assert clinic=='clinic'
            @contextmanager
            def __call__(self,clinic,contact):
                assert (clinic,contact)==('clinic',CONTACT)
                yield owner.scope
        class Factory:
            _authority=NS(_context=NS(expires_at=self.expiry))
            def check_ready(self,**kw):
                assert kw['operation']=='cancel'
                if not owner.cancel:raise PermissionError('cancel test policy disabled')
                return NS(valid_until=owner.expiry),None
            def __call__(self,cmd,guard):
                def transport(req):
                    owner.http.append(req.method)
                    s=state()
                    assert s[0]==[('claimed',)] and s[1]==(True,cmd.intent.operation_id,0)
                    assert s[2:]==(0,('held',1),('none',))
                    if req.method=='DELETE':
                        assert req.headers['If-Match']=='"etag"'
                        return HttpResponse(204)
                    i=cmd.intent
                    return HttpResponse(200,dict(id=i.event_id,etag='"etag"',status='confirmed',summary='NEXUS - TESTE FICTICIO',
                        start={'dateTime':i.start.isoformat()},end={'dateTime':i.end.isoformat()},extendedProperties={'private':{'nexusOwner':i.owner}}))
                grant=TestCalendarGrant('clinic','calendar','professional','unit',owner.expiry,'fictional-access-token-only',(WRITE_SCOPE,),True)
                return CalendarWriteCandidate(grant,transport=transport,clock=lambda:owner.now,prewrite_check=guard)
        self.engine=object.__new__(m.FamilyCancelIntegrationPG)
        self.engine.provider=Provider();self.engine.factory=Factory()
        self.composition=FamilyCalendarPilotComposition(calendar_provider=self.engine.provider,
            calendar_adapter=FamilyCalendarWritePG(connect,self.engine.provider,self.engine.factory,enabled=True),enabled=True)
        self.composition._cancel=self.engine

    def seed(self):
        i=WriteIntent('clinic','calendar','professional','unit','booking','create-operation','create',self.now+timedelta(hours=2),self.now+timedelta(hours=3))
        offer=m._json(dict(clinic='clinic',contact=CONTACT,v=1,id='A'*32))
        binding=BookingBinding(i,'slot',CONTACT,'a'*64,m._sha(offer),'revision','evidence')
        data=dict(operator_id='operator',patient_ref=CONTACT,google_account='account',service_id='service',slot_id='slot',
            time_zone='UTC',schedule_version='schedule',confirmation_ref='a'*64,idempotency_key='idempotency',
            clinic_id='clinic',calendar_id='calendar',professional_id='professional',unit_id='unit',booking_id='booking',
            operation_id='create-operation',operation='create',start=hook._instant(i.start),end=hook._instant(i.end),expected_etag=None,schema_version=2)
        ev=OccupancyV3('clinic','professional','calendar','unit','service','booking','buffer-policy',i.start,i.end,60,120)
        with connect() as c:
            tables=c.execute("SELECT schemaname,tablename FROM pg_tables WHERE schemaname IN ('public','morpheus_changes_v1','nexus_google_write_policy_v1')").fetchall()
            c.execute('TRUNCATE '+','.join('"'+s+'"."'+t+'"' for s,t in tables)+' CASCADE')
            insert(c,'nexus_family_pilot_contacts',dict(clinic_id='clinic',role='PAI',contact_digest=CONTACT,consent_confirmed=True))
            insert(c,'nexus_family_pilot_sessions',dict(clinic_id='clinic',contact_digest=CONTACT,stage='booked'))
            insert(c,'nexus_family_pilot_window',dict(clinic_id='clinic',opens_at=self.now-timedelta(seconds=10),closes_at=self.now+timedelta(seconds=290)))
            insert(c,'nexus_family_pilot_events',dict(clinic_id='clinic',event_digest='a'*64,sender_digest=CONTACT,reply_text='',delivery_state='none'))
            insert(c,'nexus_family_pilot_bookings',dict(clinic_id='clinic',slot_id='slot',contact_digest=CONTACT,role='PAI',motive='test',visit_kind='test',exams='test',confirmation_event_digest='a'*64,confirmation_offer_snapshot=offer))
            insert(c,'nexus_family_calendar_writes',dict(clinic_id='clinic',operation_id=i.operation_id,booking_id=i.booking_id,slot_id='slot',contact_digest=CONTACT,
                source_event_digest='a'*64,binding_json=_encode(binding),fingerprint=i.fingerprint,state='applied',revision=1,attempted_at=self.now,event_id=i.event_id,etag='"etag"'))
            insert(c,'trinity_test_booking_claim',dict(clinic_id='clinic',booking_id='booking',schema_version=2,confirmation_json=m._json(data),confirmation_ref='a'*64,
                professional_id='professional',starts_at=i.start,ends_at=i.end,buffer_before_seconds=60,buffer_after_seconds=120,execution_id='execution',execution_fence=3,
                policy_version='access-policy',execution_expires_at=self.expiry,state='applied',event_id=i.event_id,slot_key='idempotency',occupancy_version=3,
                occupancy_revision=1,occupancy_state='held',buffer_policy_revision='buffer-policy',buffer_policy_digest=ev.buffer_digest(),occupancy_digest=ev.occupancy_digest()))
            with c.cursor() as cur:
                self.scope.begin(cur)
                m.stage_initial_booking(cur,binding,WriteOutcome('applied','created',i.event_id,'"etag"'))
        assert state()[1]==(True,None,0)

    def ingest(self,body,identity,button=False):
        msg=dict(id=identity,**{'from':SENDER},type='interactive' if button else 'text')
        if button:msg['interactive']={'type':'button_reply','button_reply':{'id':body,'title':'Confirmar'}}
        else:msg['text']={'body':body}
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':PHONE},'messages':[msg]}}]}]}).encode()
        signature='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        inspect_signed_webhook(raw,signature,app_secret=SECRET,clinic_phone_ids={'clinic':PHONE})
        # Only replaces protected service connection with explicit disposable socket.
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service',side_effect=lambda *a,**kw:connect()):
            return self.composition.ingest(raw,clinic_id='clinic',digest_key=KEY,test_phone_number_id=PHONE,dsn=DSN,offer_ttl_seconds=60)

    def confirm(self):
        prompt=self.ingest('CANCELAR','wamid.request')
        with connect() as c:
            payload=c.execute('SELECT reply_payload FROM nexus_family_pilot_events WHERE event_digest=%s',(prompt['event_digest'],)).fetchone()[0]
        self.button=payload['interactive']['action']['buttons'][0]['reply']['id']
        result=self.ingest(self.button,'wamid.confirm',True)
        assert result['reply'] is None
        self.op=result['_private_cancel'][3]
        return result

    def run(self):
        original=FamilyCancelNoticePG.__call__
        def notice(adapter,cur,cmd):
            result=original(adapter,cur,cmd)
            # Other connection cannot see any of this finalization before COMMIT.
            assert state()==([('claimed',)],(True,self.op,0),0,('held',1),('none',))
            if self.fail:raise RuntimeError('deliberate failure after outbox staging')
            return result
        with patch.object(FamilyCancelNoticePG,'__call__',notice):
            return self.engine.run_once(clinic='clinic',contact=CONTACT,operation=self.op)

if __name__=='__main__':
    import sys
    if '--resume-cases' not in sys.argv:ddl()
    happy=Case();happy.seed();happy.confirm()
    assert happy.run()==m.CancelProgress('applied',True,True)
    assert state()==([('applied',)],(False,None,1),1,('cancelled',2),('queued',))
    assert happy.http==['GET','DELETE']
    print('1 Happy path: signed composition ingest, actual PG initial booking/claim/finalization/outbox and separate-connection visibility PASS',flush=True)
    assert happy.ingest(happy.button,'wamid.confirm',True)['new'] is False
    assert happy.run().state=='reconciliation_required'
    assert happy.engine.recover(clinic='clinic',contact=CONTACT,operation=happy.op)==m.CancelProgress('applied',True,True)
    assert happy.http==['GET','DELETE']
    try:
        with connect() as c:c.execute("UPDATE nexus_family_cancel_confirmations SET confirmation_digest=%s",('f'*64,))
    except psycopg.errors.RaiseException:pass
    else:raise AssertionError('immutable confirmation changed')
    try:
        with connect() as c:
            insert(c,'nexus_family_cancel_confirmations',dict(clinic_id='clinic',contact_digest='f'*64,challenge='f'*32,snapshot_json='{}',requested_event='a'*64,expires_at=happy.expiry))
    except psycopg.errors.ForeignKeyViolation:pass
    else:raise AssertionError('foreign sender FK accepted')
    print('3 Replay: duplicate signed ingest, no second DELETE, read-only recovery, real trigger and deferred sender FK PASS',flush=True)
    failure=Case();failure.seed();failure.confirm();failure.fail=True
    assert failure.run().state=='reconciliation_required'
    assert state()==([('claimed',)],(True,failure.op,0),0,('held',1),('none',))
    assert failure.run().state=='reconciliation_required'
    assert failure.http==['GET','DELETE']
    assert failure.engine.recover(clinic='clinic',contact=CONTACT,operation=failure.op).state=='reconciliation_required'
    print('2 Failure after outbox staging: all finalization writes rolled back, prior claim retained, no DELETE retry PASS',flush=True)
    print('LIMITS: actual PG16 SQL/transactions; synthetic authority/config/Google transport; no full supervised WSGI lifecycle or real providers.',flush=True)
