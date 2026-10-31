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
# DSN is the fixed loopback fixture imported from test_real_pg.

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
