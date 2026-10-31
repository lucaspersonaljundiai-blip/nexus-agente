"""Explicit disposable PG16 acceptance; no external provider or production DSN.
Actual SQL/ingest/candidate; injected config, READ evidence and policy are doubles.
"""
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
from unittest.mock import patch
import psycopg
import manual_cancel_pg16 as base
from nexus_adaptacao import family_cancel_integration_pg as m
from nexus_adaptacao.family_calendar_provider_pg import ApprovedConfiguration,_Scope
from nexus_adaptacao.rules import ServiceProfile,Practitioner,Slot
from nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate,TestCalendarGrant,HttpResponse,WRITE_SCOPE
from nexus_adaptacao.pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction,ProjectionV3Rejected
base.DSN='postgresql://postgres@/nexus_reschedule_test?host=/tmp/nexus-reschedule-pg16/socket'

class Case(base.Case):
    def __init__(self):
        super().__init__();self.timeout=False;self.allowed=True;self.refreshes=0;self.read_started=self.now
        self.start=self.now+timedelta(hours=5)
        self.config=ApprovedConfiguration('clinic','calendar','buffer-policy','test-config',
            ServiceProfile('service','test',60,buffer_before_minutes=1,buffer_after_minutes=2),
            Practitioner('professional',frozenset(['test'])),'unit',
            (Slot('next','service','professional','unit',self.start,self.start+timedelta(minutes=62)),),120)
        self.scope.clinic='clinic';self.scope.digest=base.CONTACT
        self.scope.owner=NS(check=lambda cur,b: b.contact_digest==base.CONTACT)
        self.scope._load=lambda cur,**kw:(self.config,'sha','evidence',self.read_started,NS(blockers=()),datetime.now(timezone.utc))
        self.scope._template=lambda c,s,e:_Scope._template(self.scope,c,s,e)
        self.engine.provider._config=lambda cur,clinic:(self.config,'raw','sha')
        owner=self
        class Factory:
            _authority=NS(_context=NS(expires_at=self.expiry))
            _can_execute=staticmethod(lambda:True)
            def check_ready(self,**kw):
                assert kw['operation']=='reschedule'
                if not owner.allowed:raise PermissionError('Synthetic reschedule policy denied; CREATE alone insufficient')
                return NS(valid_until=owner.expiry),None
            def __call__(self,cmd,guard):
                def transport(req):
                    owner.http.append(req.method)
                    assert base.state()==([('claimed',)],(True,cmd.intent.operation_id,0),0,('held',1),('none',))
                    moving=req.method=='PATCH'
                    if moving:
                        assert req.headers['If-Match']=='"etag"'
                        if owner.timeout:raise TimeoutError('synthetic PATCH uncertain')
                    i=cmd.intent
                    return HttpResponse(200,dict(id=i.event_id,etag='"new"' if moving else '"etag"',status='confirmed',summary='NEXUS - TESTE FICTICIO',
                        start={'dateTime':(i.start if moving else owner.now+timedelta(hours=2)).isoformat()},
                        end={'dateTime':(i.end if moving else owner.now+timedelta(hours=3)).isoformat()},
                        extendedProperties={'private':dict(nexusOwner=i.owner,**({'nexusIntent':i.fingerprint} if moving else {}))}))
                grant=TestCalendarGrant('clinic','calendar','professional','unit',owner.expiry,'fictional-access-token-only',(WRITE_SCOPE,),True)
                return CalendarWriteCandidate(grant,transport=transport,clock=lambda:datetime.now(timezone.utc),prewrite_check=guard)
        self.engine.factory=Factory();self.engine.reschedule_enabled=True;self.engine.cancel_enabled=False
        self.composition._adapter._candidate=self.engine.factory
        def refresh(clinic,active):
            assert clinic=='clinic' and active()
            with base.connect() as c:
                confirmed=c.execute('SELECT recorded_at FROM nexus_family_pilot_events WHERE event_digest=(SELECT confirmation_event FROM nexus_family_cancel_confirmations)').fetchone()[0]
                self.read_started=c.execute('SELECT clock_timestamp()').fetchone()[0]
                assert self.read_started>confirmed
                assert c.execute('SELECT count(*) FROM morpheus_changes_v1.operations').fetchone()==(0,)
            self.refreshes+=1
            return 'evidence'
        self.engine._refresh=refresh
        class ReadAuthority:
            _binding=()
            def __call__(self,*args):return True
        self.engine.provider._current_read_authority=ReadAuthority()

    def confirm(self):
        prompt=self.ingest('REMARCAR','wamid.request')
        with base.connect() as c:
            payload=c.execute('SELECT reply_payload FROM nexus_family_pilot_events WHERE event_digest=%s',(prompt['event_digest'],)).fetchone()[0]
        self.button=payload['interactive']['action']['buttons'][0]['reply']['id']
        result=self.ingest(self.button,'wamid.confirm',True)
        assert result['reply'] is None
        self.op=result['_private_cancel'][3]

    def holds(self):
        with base.connect() as c, c.cursor() as cur:
            self.scope.begin(cur)
            return read_occupancy_v3_in_transaction(cur,clinic_id='clinic',professional_id='professional',enabled=True)

    def view(self):
        with base.connect() as c, c.cursor() as cur:
            c.execute("INSERT INTO nexus_family_pilot_contacts(clinic_id,role,contact_digest,consent_confirmed) VALUES ('clinic','MEDICO',%s,TRUE) ON CONFLICT DO NOTHING",('d'*64,))
            return self.engine.doctor_view(cur,'clinic','d'*64)

def check_uncertain_and_ack():
    uncertain=Case();uncertain.seed();uncertain.confirm();uncertain.timeout=True
    assert uncertain.run().state=='reconciliation_required'
    assert {h.lane for h in uncertain.holds()}=={'create','change-destination'}
    observed=list(uncertain.http)
    assert observed==['GET','PATCH','GET']  # candidate's conservative GET reconciliation
    assert uncertain.run().state=='reconciliation_required' and uncertain.http==observed
    assert base.state()==([('claimed',)],(True,uncertain.op,0),0,('held',1),('none',))
    assert 'NAO CONFIRMADO' in uncertain.view()
    print('2b PATCH timeout: real PG retains both holds and unqueued source; no retry PASS',flush=True)
    ack=Case();ack.seed();ack.confirm()
    lost=[False]
    @contextmanager
    def uncertain_commit():
        with base.connect() as c:
            yield c
            applied=c.execute("SELECT state FROM morpheus_changes_v1.operations").fetchone()==('applied',)
        if applied and not lost[0]:
            lost[0]=True
            raise OSError('Synthetic lost final COMMIT acknowledgment; PG commit completed')
    ack.engine.provider.connect=uncertain_commit
    assert ack.run().state=='reconciliation_required' and lost[0]
    ack.engine.provider.connect=base.connect
    assert ack.engine.recover(clinic='clinic',contact=base.CONTACT,operation=ack.op)==m.CancelProgress('applied',True,True)
    assert ack.run().state=='reconciliation_required' and ack.http==['GET','PATCH']
    print('3b Lost final COMMIT acknowledgment: actual committed chain recovered by read, no duplicate PATCH PASS',flush=True)
    print('LIMITS: SQL/DDL/transactions/ingest/constraints/projection are real; READ snapshot/config/policy and Google HTTP are doubles. No real provider, SCRAM/TLS or full supervisor lifecycle.',flush=True)

if __name__=='__main__':
    import sys
    if '--uncertain-only' in sys.argv:
        check_uncertain_and_ack();sys.exit(0)
    base.ddl()
    with psycopg.connect(base.DSN,autocommit=True) as c:
        c.execute((base.ROOT/'nexus_integrado/sql/family_reschedule_integration_v3.sql').read_text())
        column=c.execute("SELECT is_nullable,column_default FROM information_schema.columns WHERE table_schema='nexus_google_write_policy_v1' AND table_name='policies' AND column_name='reschedule_authorized'").fetchone()
        assert column==('NO','false'),column
        print('DDL remarcacao sobre cancelamento v1/catalog: PASS',flush=True)
    happy=Case();happy.seed()
    happy.allowed=False
    try:happy.confirm()
    except PermissionError:pass
    else:raise AssertionError('Synthetic denied policy accepted')
    assert happy.http==[]
    happy.allowed=True;happy.confirm()
    assert happy.run()==m.CancelProgress('applied',True,True),base.state()
    assert base.state()==([('applied',)],(True,None,1),1,('superseded',2),('queued',))
    holds=happy.holds();assert len(holds)==1 and holds[0].lane=='booking' and holds[0].occupancy.start==happy.start
    view=happy.view();assert 'REMARCADO' in view and happy.start.isoformat() in view
    assert happy.refreshes==1 and happy.http==['GET','PATCH']
    print('1 Happy: signed ingest+button, READ-after-confirm (double), PG claim before HTTP, atomic finalization visibility, destination hold and doctor current time PASS',flush=True)
    assert happy.ingest(happy.button,'wamid.confirm',True)['new'] is False
    assert happy.run().state=='reconciliation_required'
    assert happy.engine.recover(clinic='clinic',contact=base.CONTACT,operation=happy.op)==m.CancelProgress('applied',True,True)
    assert happy.http==['GET','PATCH'] and happy.refreshes==1
    with base.connect() as c:
        c.execute('DELETE FROM morpheus_changes_v1.applied_events')
        try:
            with c.cursor() as cur:read_occupancy_v3_in_transaction(cur,clinic_id='clinic',professional_id='professional',enabled=True)
        except ProjectionV3Rejected:pass
        else:raise AssertionError('Missing lineage accepted')
        c.rollback()
    try:
        with base.connect() as c:c.execute('UPDATE nexus_family_cancel_confirmations SET confirmation_digest=%s',('f'*64,))
    except psycopg.errors.RaiseException:pass
    else:raise AssertionError('Immutable confirmation changed')
    try:
        with base.connect() as c:
            base.insert(c,'nexus_family_cancel_confirmations',dict(clinic_id='clinic',contact_digest='f'*64,challenge='f'*32,snapshot_json='{}',requested_event='a'*64,expires_at=happy.expiry))
    except psycopg.errors.ForeignKeyViolation:pass
    else:raise AssertionError('Foreign sender accepted')
    print('3 Replay/recovery: no duplicate READ/PATCH/outbox; missing lineage closed; immutable trigger and sender FK PASS',flush=True)
    failure=Case();failure.seed();failure.confirm();failure.fail=True
    assert failure.run().state=='reconciliation_required'
    assert base.state()==([('claimed',)],(True,failure.op,0),0,('held',1),('none',))
    assert {h.lane for h in failure.holds()}=={'create','change-destination'}
    assert failure.run().state=='reconciliation_required' and failure.http==['GET','PATCH']
    assert 'NAO CONFIRMADO' in failure.view()
    print('2 Rollback after outbox: operation/booking/event/origin/outbox rolled back together; source+destination held; no retry PASS',flush=True)
    check_uncertain_and_ack()
