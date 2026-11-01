"""Synthetic end-to-end contract test: SQL and authorities are test doubles.

Runs actual ingest, READ adapter, offer handling, journal and write candidate.
No real PostgreSQL, Google, Meta, shared scheduling authority or patient data.
"""
import copy
import json
import hmac
import io
import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from unittest.mock import patch
import test_family_pilot_calendar_gate as gate
from test_family_pilot_pg import PHONE,PATIENT
from test_family_pilot_offer_snapshot import KEY,TTL,NOW
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate,TestCalendarGrant,HttpResponse,WRITE_SCOPE
from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG, CalendarJournalRejected
from nexus_adaptacao.family_calendar_pilot_composition import FamilyCalendarPilotComposition
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver,AuthenticatedOperatorSession
from nexus_adaptacao.google_oauth_pg_storage import StoredGoogleReadCredential
from nexus_adaptacao.google_operator_calendar_reader import CurrentCalendarReadPolicy,GoogleOperatorCalendarReader

READ='https://www.googleapis.com/auth/calendar.events.readonly'

class Cursor(gate.Cursor):
    def close(self): pass
    def execute(self,sql,args=()):
        norm=' '.join(sql.split())
        if norm.startswith('UPDATE nexus_family_calendar_writes SET state=%s,revision=%s'):
            key=args[2:4];row=self.journal[key]
            self.rowcount=int(row[2]==args[4]);self.journal[key]=(row[0],args[0],args[1],row[3],row[4]);return
        if norm.startswith('UPDATE nexus_family_calendar_writes SET state=%s,event_id=%s'):
            key=args[3:5];row=self.journal[key]
            self.rowcount=int(row[2]==args[5]);self.journal[key]=(row[0],args[0],row[2],args[1],args[2]);return
        if norm.startswith('UPDATE nexus_family_pilot_events SET reply_text=%s'):
            text,clinic,event,digest=args;key=(clinic,event);row=self.event_rows[key]
            self.rowcount=int(row[2]==digest and row[3:]==('',None,'none'))
            if self.rowcount:self.event_rows[key]=row[:3]+(text,None,'queued')
            return
        return super().execute(sql,args)

class Tests(unittest.TestCase):
    def setUp(self):
        self.g=gate.CalendarGateTests('runTest');self.g.setUp();self.addCleanup(self.g.doCleanups)
        original=self.g.cur;self.g.cur=Cursor();self.g.cur.sessions=copy.deepcopy(original.sessions)
        self.cur=self.g.cur;self.calls=[];self.provider_event=None;self.fail_write=False;self.conflict=False
        intent=self.g.template.intent
        self.grant=TestCalendarGrant(intent.clinic_id,intent.calendar_id,intent.professional_id,intent.unit_id,
             NOW+timedelta(hours=1),'fixture-token-not-a-real-token-1234',(WRITE_SCOPE,),True)
        token='s'*43
        ctx=OperatorContext('i'*48,'fixture-op',intent.clinic_id,intent.calendar_id,'fixture-sub','c'*48,NOW+timedelta(hours=1))
        record=AuthenticatedOperatorSession(ctx,NOW-timedelta(minutes=1),False,True)
        digest=sha256(b'nexus-operator-session-v1\x00'+token.encode()).digest()
        resolver=GoogleOAuthOperatorSessionResolver(origin='https://fixture.invalid',load_session_by_digest=lambda d:record if d==digest else None,clock=lambda:NOW)
        scope=CalendarScope(intent.calendar_id,intent.professional_id,intent.unit_id)
        policy=CurrentCalendarReadPolicy(ctx.operator_id,ctx.clinic_id,ctx.expected_google_account,scope,'UTC','fixture-v1',NOW+timedelta(hours=1),True,True,False,False)
        credential=StoredGoogleReadCredential(ctx.clinic_id,ctx.calendar_id,ctx.expected_google_account,'fixture-read-token-not-real',NOW+timedelta(hours=1),(READ,'openid'))
        def page(url,headers):
            assert not getattr(self.cur,'_begun',False), 'provider I/O inside transaction'
            self.calls.append('READ')
            if self.conflict:
                return {'items':[{'id':'fixture-busy','start':{'dateTime':intent.start.isoformat()},'end':{'dateTime':intent.end.isoformat()}}]}
            return {'items':[]}
        self.reader=GoogleOperatorCalendarReader(resolve_operator=resolver,load_read_policy=lambda _:policy,load_credential=lambda _:credential,page_loader=page,clock=lambda:NOW,enabled=True)
        self.environ={'wsgi.url_scheme':'https','HTTP_HOST':'fixture.invalid','HTTP_COOKIE':'__Host-nexus_operator_session='+token}
        class Check:
            def __call__(check,cur,binding):
                if not self.g.locked:return False
                if self.conflict or any(x.start<binding.intent.end and x.end>binding.intent.start for x in self.snapshot.blockers):return False
                return binding.intent==self.g.template.intent and binding.mapping_revision==self.g.template.mapping_revision
            def reconcile(check,cur,binding):
                return self.g.locked and binding.intent==self.g.template.intent
            def begin(check,cur):self.g.begin(cur)
            def prepare(check,cur,binding):self.g.prepare(cur,binding)
            def claim(check,cur,binding,*,recovery=False):
                assert check.reconcile(cur,binding) if recovery else check(cur,binding)
                cur._claimed=True
            def finalize(check,cur,binding,outcome):
                assert check.reconcile(cur,binding);cur._finalized=True
        self.g.check=Check()
        def options(cur):
            if any(x.start<intent.end and x.end>intent.start for x in self.snapshot.blockers):return ()
            return (('Synthetic test slot',self.g.template),)
        self.g.options=options
        def connection():self.g.conn=gate.Connection(self.cur);return self.g.conn
        @contextmanager
        def provider(clinic,digest):
            self.snapshot=self.reader.read(self.environ,period_start=NOW,period_end=NOW+timedelta(days=2))
            with self.g.provider(clinic,digest) as scope:
                yield scope
        self.provider=provider
        @contextmanager
        def authority(binding):
            self.snapshot=self.reader.read(self.environ,period_start=NOW,period_end=NOW+timedelta(days=2))
            self.g.locked=True
            try:yield self.g.check
            finally:self.g.locked=False
        def transport(request):
            self.calls.append(request.method)
            if request.method=='GET':return HttpResponse(200,copy.deepcopy(self.provider_event)) if self.provider_event and not self.fail_write else HttpResponse(404)
            assert request.method=='POST'
            self.provider_event=copy.deepcopy(request.body);self.provider_event['etag']='"fixture-v1"'
            if self.fail_write:raise TimeoutError('fixture')
            return HttpResponse(201,copy.deepcopy(self.provider_event))
        def candidate(binding,prewrite):return CalendarWriteCandidate(self.grant,transport=transport,clock=lambda:NOW,prewrite_check=prewrite)
        self.adapter=FamilyCalendarWritePG(connection,authority,candidate,enabled=True)
        self.bridge=FamilyCalendarPilotComposition(calendar_provider=self.provider,calendar_adapter=self.adapter,enabled=True)
    def ingest(self,raw):
        self.g.conn=gate.Connection(self.cur)
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service',return_value=self.g.conn),patch('nexus_adaptacao.family_pilot_window.phase',return_value='open'):
            return self.bridge.ingest(raw,clinic_id=self.g.clinic,digest_key=KEY,test_phone_number_id=PHONE,dsn='postgresql://fixture',offer_ttl_seconds=TTL)
    def without_preference(self):
        offer=json.loads(self.cur.sessions[self.g.key]['offer_snapshot'])
        self.ingest(self.g.raw(pilot._offer_code(offer,'preference:mode:any','preference',KEY),'button_reply'))
        return json.loads(self.cur.sessions[self.g.key]['offer_snapshot'])
    def offer_and_confirm(self):
        offer_reply=self.ingest(self.g.raw('2'))
        offer=self.without_preference()
        slot=self.g.template.slot_id
        self.ingest(self.g.raw(pilot._offer_code(offer,slot,'select',KEY),'list_reply'))
        confirm=self.g.raw(pilot._offer_code(offer,slot,'confirm',KEY),'button_reply')
        result=self.ingest(confirm)
        return offer_reply,confirm,result
    def test_message_to_read_offer_explicit_confirm_create_response_and_replay(self):
        def receive(raw):
            return self.ingest(raw)
        self.cur.sessions[self.g.key]=dict(stage='idle',motive=None,visit_kind=None,
            exams=None,exam_kind=None,selected_slot=None,offer_snapshot=None)
        receive(self.g.raw('NEXUS PILOTO'))
        receive(self.g.raw('1'))  # synthetic motive
        receive(self.g.raw('1'))  # synthetic first visit
        receive(self.g.raw('2'))  # synthetic response; now offer the slot
        self.assertIn('READ',self.calls)
        offer=self.without_preference();slot=self.g.template.slot_id
        receive(self.g.raw(pilot._offer_code(offer,slot,'select',KEY),'list_reply'))
        confirm=self.g.raw(pilot._offer_code(offer,slot,'confirm',KEY),'button_reply')
        receive(confirm)
        parsed=pilot._parse(confirm,phone_id=PHONE)
        digest=pilot._digest(KEY,'family_pilot_event',self.g.clinic,parsed['kind'],parsed['provider_id'],parsed.get('status',''))
        self.assertEqual(self.cur.event_rows[(self.g.clinic,digest)][5],'none')
        self.assertEqual(self.cur.journal[(self.g.clinic,'operation')][1],'staged')
        event_count=len(self.cur.events);receive(confirm);self.assertEqual(len(self.cur.events),event_count)
        outcome=self.bridge.process_staged(clinic_id=self.g.clinic,operation_id='operation')
        self.assertEqual((outcome.state,outcome.confirmation_queued),('applied',True))
        response=self.cur.event_rows[(self.g.clinic,digest)]
        self.assertEqual(response[5],'queued');self.assertIn('confirmado',response[3])
        self.assertEqual(self.calls.count('POST'),1)
        again=self.bridge.process_staged(clinic_id=self.g.clinic,operation_id='operation')
        self.assertEqual(again.state,'applied');self.assertEqual(self.calls.count('POST'),1)
    def test_conflicting_occupancy_does_not_offer_or_create(self):
        self.conflict=True
        result=self.ingest(self.g.raw('2'))
        self.assertNotIn('Synthetic test slot',result['reply']);self.assertFalse(self.cur.journal)
        self.assertNotIn('POST',self.calls)
    def test_foreign_tenant_or_sender_mapping_never_offered(self):
        original=self.g.template
        for changed in (replace(original,intent=replace(original.intent,clinic_id='foreign-clinic')),
                        replace(original,contact_digest='f'*64)):
            with self.subTest(kind='foreign mapping'):
                self.g.template=changed
                with self.assertRaises(CalendarJournalRejected):self.ingest(self.g.raw('2'))
                self.assertFalse(self.cur.journal);self.assertFalse(self.cur.bookings)
        self.g.template=original
        self.assertNotIn('POST',self.calls)
    def test_confirmation_must_be_current_bound_button(self):
        self.ingest(self.g.raw('2'))
        offer=self.without_preference();slot=self.g.template.slot_id
        self.ingest(self.g.raw(pilot._offer_code(offer,slot,'select',KEY),'list_reply'))
        self.ingest(self.g.raw('CONFIRMAR'))
        self.assertFalse(self.cur.journal);self.assertFalse(self.cur.bookings);self.assertNotIn('POST',self.calls)
    def test_foreign_calendar_grant_cannot_create(self):
        self.offer_and_confirm();self.grant=replace(self.grant,calendar_id='foreign@example.invalid')
        result=self.bridge.process_staged(clinic_id=self.g.clinic,operation_id='operation')
        self.assertEqual(result.state,'unknown');self.assertNotIn('POST',self.calls)

    def test_new_conflict_before_worker_prevents_create(self):
        _,_,result=self.offer_and_confirm();self.conflict=True
        outcome=self.bridge.process_staged(clinic_id=self.g.clinic,operation_id='operation')
        self.assertEqual(outcome.state,'unknown');self.assertNotIn('POST',self.calls)
        self.assertEqual(self.cur.event_rows[(self.g.clinic,result['event_digest'])][5],'none')

    def test_uncertain_create_never_reposts(self):
        _,_,result=self.offer_and_confirm();self.fail_write=True
        first=self.bridge.process_staged(clinic_id=self.g.clinic,operation_id='operation')
        self.assertEqual(first.state,'unknown');self.assertEqual(self.calls.count('POST'),1)
        self.assertEqual(self.cur.event_rows[(self.g.clinic,result['event_digest'])][5],'none')
        self.bridge.process_staged(clinic_id=self.g.clinic,operation_id='operation')
        self.assertEqual(self.calls.count('POST'),1)
        self.fail_write=False
        resolved=self.bridge.process_staged(clinic_id=self.g.clinic,operation_id='operation')
        self.assertEqual(resolved.state,'applied');self.assertEqual(self.calls.count('POST'),1)
    def test_signed_whatsapp_host_mount_rejects_wrong_signature_and_deduplicates(self):
        from nexus_adaptacao.meta_webhook_application import bind_calendar_pilot
        host=bind_calendar_pilot(self.bridge)
        raw=self.g.raw('2');secret='fixture-meta-secret-0123456789abcdef'
        signed='sha256='+hmac.new(secret.encode(),raw,'sha256').hexdigest()
        env={'PATH_INFO':'/webhooks/whatsapp','REQUEST_METHOD':'POST','QUERY_STRING':'',
             'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),
             'HTTP_X_HUB_SIGNATURE_256':signed}
        config={'NEXUS_META_PROBE_ENABLED':'1','NEXUS_META_APP_SECRET':secret,
            'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({self.g.clinic:PHONE}),
            'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_EVENT_DIGEST_KEY':KEY.decode(),
            'NEXUS_META_TEST_PHONE_NUMBER_ID':PHONE,'NEXUS_META_POSTGRES_DSN':'postgresql://fixture'}
        def call(signature):
            result={};self.g.conn=gate.Connection(self.cur)
            with patch.dict(os.environ,config,clear=True),patch('nexus_adaptacao.google_service_scram_pg.connect_service',return_value=self.g.conn),patch('nexus_adaptacao.family_pilot_window.phase',return_value='open'):
                body=b''.join(host(env|{'wsgi.input':io.BytesIO(raw),'HTTP_X_HUB_SIGNATURE_256':signature},
                    lambda status,headers:result.update(status=status)))
            return result['status'],body
        self.assertEqual(call('sha256='+'0'*64)[0],'403 Forbidden');self.assertEqual(self.calls,[])
        self.assertEqual(call(signed),('503 Service Unavailable',b'supervisor_required'))
        self.assertEqual(self.calls,[]);self.assertFalse(self.cur.events)

    def test_disabled_before_ingest_or_worker(self):
        bridge=FamilyCalendarPilotComposition(calendar_provider=self.g.provider,calendar_adapter=self.adapter)
        with self.assertRaises(PermissionError):bridge.ingest(b'fixture',clinic_id='fixture',digest_key=KEY,test_phone_number_id=PHONE,dsn='fixture',offer_ttl_seconds=TTL)
        with self.assertRaises(PermissionError):bridge.process_staged(clinic_id='fixture',operation_id='fixture')
        self.assertEqual(self.calls,[])

if __name__=='__main__':unittest.main()
