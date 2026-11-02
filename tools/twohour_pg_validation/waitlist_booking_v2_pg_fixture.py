"""Prepared NXW2 PG fixture: real ingest/owner/journal, no target INSERT.

Only historical CREATE/first delivery and fixture fence are seeded. HTTP and
READ/config authentication are explicit doubles; no provider CREATE is allowed.
No DB/network calls at import. New manifest must be verified before DB-capable
imports. Existing episode/bridge manifests are never modified or bypassed.
"""
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
ACK='fictitious-local-service-only'
MANIFEST=HERE/'waitlist_booking_v2_pg_manifest.json'

def verify_sources():
    if os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG')!=ACK:
        raise PermissionError('Explicit existing disposable acknowledgement required')
    record=json.loads(MANIFEST.read_text())
    if (record.get('postgres_version_num')!=160015 or
            record.get('frozen_patch_sha256')!='17a93db7fcfc4ae9f97a8e4081645326274b8708398888054203726ee9485946'
            or not record.get('required_sha256')):
        raise PermissionError('Reviewed NXW2 source closure/version/base required')
    for path,expected in record['required_sha256'].items():
        candidate=(ROOT/path).resolve()
        if not candidate.is_relative_to(ROOT.resolve()):
            raise PermissionError('NXW2 pin escaped reviewed tree')
        if hashlib.sha256(candidate.read_bytes()).hexdigest()!=expected:
            raise PermissionError('NXW2 source mismatch: '+path)

# Verification is read-only and precedes imports that expose connection/reset.
verify_sources()
for name,expected in (('test_activation_acl_pg',HERE/'test_activation_acl_pg.py'),
                      ('manual_cancel_pg16',HERE/'fullflow_fixture/manual_cancel_pg16.py'),
                      ('episode_runtime_fixture',HERE/'episode_runtime_fixture.py'),
                      ('test_real_pg',HERE/'test_real_pg.py')):
    cached=sys.modules.get(name)
    if cached is not None and Path(getattr(cached,'__file__','')).resolve()!=expected.resolve():
        raise PermissionError('Cached NXW2 fixture source differs: '+name)
    spec=importlib.util.find_spec(name)
    if spec is None or spec.origin is None or Path(spec.origin).resolve()!=expected.resolve():
        raise PermissionError('Resolved NXW2 fixture source differs: '+name)
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime,timedelta
import hmac
import subprocess
import time
from unittest.mock import patch
import psycopg
from psycopg.types.json import Jsonb
import test_activation_acl_pg as acl
import manual_cancel_pg16 as base
import episode_runtime_fixture as episode_module
from episode_runtime_fixture import RuntimeEpisodeCase,Confirmation
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import family_pilot_send_once as sender
from nexus_adaptacao import family_pilot_receipts as receipts
from nexus_adaptacao import family_waitlist_handoff_pg as handoff_module
from nexus_adaptacao.family_waitlist_pg import FamilyWaitlistPG
from nexus_adaptacao.family_waitlist_confirmation_bridge import FamilyWaitlistConfirmationBridge
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
from nexus_adaptacao.integration_envelope import inspect_signed_webhook
from nexus_adaptacao.rules import ServiceProfile,Slot

# Reject cached helpers from another checkout; a hash of local bytes alone does
# not prove Python imported those bytes. No connection has been acquired.
for module,expected in ((episode_module,HERE/'episode_runtime_fixture.py'),
                        (acl,HERE/'test_activation_acl_pg.py'),
                        (base,HERE/'fullflow_fixture/manual_cancel_pg16.py'),
                        (pilot,ROOT/'nexus_integrado/nexus_adaptacao/family_pilot_pg.py')):
    if Path(module.__file__).resolve()!=expected.resolve():
        raise PermissionError('NXW2 fixture imported a different source tree')
for name,module in tuple(sys.modules.items()):
    if name.startswith('nexus_adaptacao.') and getattr(module,'__file__',None):
        if not Path(module.__file__).resolve().is_relative_to((ROOT/'nexus_integrado').resolve()):
            raise PermissionError('NXW2 runtime module escaped reviewed source tree: '+name)

RUN='fullflow-run-0001';GROUP=b'n'*32
FIRST_PROVIDER='wamid.nxw2-historical-first';SECOND_PROVIDER='wamid.nxw2-confirmation'


def install():
    """Explicit guarded disposable renderer; never invoked by import."""
    verify_sources();acl.acknowledge()
    with acl.owner() as db:acl.validate(db,acl.OWNER)
    for name in ('family_waitlist_preparation_REVIEW_ONLY.sql',
                 'family_waitlist_audit_outcome_REVIEW_ONLY.sql',
                 'family_waitlist_handoff_REVIEW_ONLY.sql',
                 'family_waitlist_confirmation_dispatch_REVIEW_ONLY.sql'):
        raw=(ROOT/'nexus_integrado/sql'/name).read_text()
        if not raw.rstrip().endswith('ROLLBACK;'):raise AssertionError('Review DDL required')
        at=raw.rfind('ROLLBACK;');raw=raw[:at]+'COMMIT;'+raw[at+len('ROLLBACK;'):]
        env={k:v for k,v in os.environ.items() if not k.startswith('PG')}
        result=subprocess.run(['psql','-X','-q',psycopg.conninfo.make_conninfo(base.DSN,user=acl.OWNER),
            '-v','ON_ERROR_STOP=1','-v','private_owner='+acl.OWNER,
            '-v','pilot_clinic=clinic','-v','pilot_run='+RUN],
            input=raw,text=True,capture_output=True,env=env,timeout=35)
        if result.returncode:raise AssertionError('Guarded NXW2 fixture DDL rejected: '+result.stderr[-1600:])


class Fixture(RuntimeEpisodeCase):
    def __init__(self,predecessor):
        verify_sources();acl.acknowledge()
        super().__init__(predecessor)
        self.active=True;self._offer_ttl=60;self.http_calls=[];self.last_selection=None
        self.acceptance=None;self.offer_v2=None
        # Match the actual predecessor vacancy (+2h to +3h), not the ordinary
        # episode fixture's deliberately different +4h aliases.
        start=self.now+timedelta(hours=2)
        self.config=replace(self.config,revision='nxw2-pg-fixture',
            service=ServiceProfile('service','fixture',60,buffer_before_minutes=1,buffer_after_minutes=2),
            slots=(Slot('nxw2-slot','service','professional','unit',start,
                start+timedelta(hours=1),source_version='nxw2-pg-fixture'),))
        case=self
        class CurrentReadBoundary:
            _binding=('fixture-current-read',)
            def __call__(self,cur,config,binding):
                return binding==self._binding and case._authenticate(cur,config)
        self.provider._current_read_authority=CurrentReadBoundary()
        self.waitlist=FamilyWaitlistPG(provider=self.provider,clinic=self.clinic,run_id=RUN,
            still_active=lambda:self.active,refresh=lambda clinic,active:self.refresh_waitlist(clinic,active),enabled=True)
        self.handoff=handoff_module.FamilyWaitlistHandoffPG(waitlist=self.waitlist,
            digest_key=base.KEY,enabled=True,booking_enabled=True)
        self.waitlist._handoff=self.handoff
        predecessor.engine._waitlist_release=self.waitlist.record_release
        self.gate=PostgresPilotRefreshFence(connect=self.connect,group_id=GROUP,
            clinic_id=self.clinic,run_id=RUN,principal=self.expected_user,enabled=True)
        self.bridge=FamilyWaitlistConfirmationBridge(handoff=self.handoff,admission=self.gate,enabled=True)
        self.composition._waitlist=self.waitlist
        self.composition._waitlist_handoff=self.handoff
        self.composition._waitlist_bridge=self.bridge
        self.env={k:'1' for k in ('NEXUS_META_FAMILY_PILOT_ENABLED','NEXUS_META_FAMILY_PILOT_SEND_ENABLED',
            'NEXUS_META_FAMILY_SEND_APPROVED','NEXUS_META_FAMILY_INTERACTIVE_BUTTONS_ENABLED')}
        self.env.update(NEXUS_FAMILY_SEND_ALLOWED_ROLE='PAI',NEXUS_META_TEST_PHONE_NUMBER_ID=base.PHONE,
            NEXUS_META_EVENT_DIGEST_KEY=base.KEY.decode(),NEXUS_META_ACCESS_TOKEN='synthetic-only-'+('x'*40),
            NEXUS_META_GRAPH_VERSION='v24.0',NEXUS_META_POSTGRES_DSN=base.INGEST_DSN_URI)

    def refresh_waitlist(self,clinic,active):
        if clinic!=self.clinic or active() is not True:raise PermissionError('Fixture READ gate')
        return self.refresh()

    def raw(self,*args,**kwargs):
        data=json.loads(super().raw(*args,**kwargs))
        with self.connect() as db:now=db.execute('SELECT clock_timestamp()').fetchone()[0]
        data['entry'][0]['changes'][0]['value']['messages'][0]['timestamp']=str(int(now.timestamp()))
        return json.dumps(data,separators=(',',':')).encode()

    def ingest(self,raw,identity=None,button=False,*,sender=base.SENDER):
        if identity is not None:raw=self.raw(raw,identity,sender=sender,kind='button_reply' if button else 'text')
        if not self._boundary:raise AssertionError('Use service_boundary around NXW2 operations')
        signature='sha256='+hmac.new(base.SECRET,raw,hashlib.sha256).hexdigest()
        inspect_signed_webhook(raw,signature,app_secret=base.SECRET,clinic_phone_ids={self.clinic:base.PHONE})
        return self.composition.ingest(raw,clinic_id=self.clinic,digest_key=base.KEY,
            test_phone_number_id=base.PHONE,dsn=base.INGEST_DSN_URI,offer_ttl_seconds=self._offer_ttl)

    def ready(self):
        """After real predecessor cancellation + episode migration; no target seed."""
        with self.connect() as db:
            db.execute("INSERT INTO nexus_pilot_refresh_v1.fences(group_id,clinic_id,run_id,generation,state,authority_until,read_refresh_authorized,write_refresh_authorized,refresh_ready_until) SELECT %s,clinic_id,active_run_id,1,'RUNNING',closes_at,TRUE,TRUE,least(closes_at,clock_timestamp()+interval '5 minutes') FROM nexus_family_pilot_window WHERE clinic_id=%s",(GROUP,self.clinic))
        self.refresh()
        self._offer_ttl=1
        try:
            for suffix,text in (('restart','REINICIAR'),('motive','1'),('visit','1'),('exams','2')):
                self.ingest(text,'wamid.nxw2.'+suffix)
        finally:self._offer_ttl=60
        # Natural expiry of the real, bounded ordinary offer; never rewrite it.
        ordinary=json.loads(self.offer())
        deadline=datetime.fromisoformat(ordinary['expires'])
        end=time.monotonic()+5
        while True:
            with self.connect() as db:now=db.execute('SELECT clock_timestamp()').fetchone()[0]
            if now>=deadline:break
            if time.monotonic()>=end:raise AssertionError('One-second ordinary offer did not expire')
            time.sleep(.02)
        self.ingest('ENTRAR NA FILA','wamid.nxw2.join')
        if self.waitlist.tick()!=1:raise AssertionError('Real vacancy preparation not produced')
        if self.handoff.tick()!=1:raise AssertionError('Real protocol2 handoff not produced')
        with self.connect() as db:
            rows=db.execute('SELECT offer_json FROM nexus_family_waitlist_handoffs WHERE clinic_id=%s AND contact_digest=%s',
                (self.clinic,self.contact(base.SENDER))).fetchall()
        if len(rows)!=1:raise AssertionError('Exact handoff required')
        self.offer_v2=json.loads(rows[0][0]);self._seed_historical_first_delivery()
        return self

    def _seed_historical_first_delivery(self):
        """Explicit historical receipt fixture, NOT a claim of proactive send."""
        plan=handoff_module.payload(self.offer_v2,'select',base.KEY);event='d'*64
        contact=self.contact(base.SENDER)
        ref=receipts._identity(clinic_id=self.clinic,phone_id=base.PHONE,
            sender_digest=contact,provider_id=FIRST_PROVIDER,digest_key=base.KEY)
        with self.connect() as db:
            acl.insert(db,'nexus_family_pilot_events',dict(clinic_id=self.clinic,event_digest=event,
                sender_digest=contact,reply_text=plan['text'],reply_payload=Jsonb(plan),delivery_state='accepted'))
            acl.insert(db,'nexus_family_reply_refs',dict(clinic_id=self.clinic,provider_ref=ref,event_digest=event))
            acl.insert(db,'nexus_family_reply_receipts',dict(clinic_id=self.clinic,provider_ref=ref,provider_state='delivered'))

    def select(self):
        self.refresh()
        with self.gate.operation(kind='request'):
            self.last_selection=self.ingest(self.raw(handoff_module.code(self.offer_v2,'select',base.KEY),
                'wamid.nxw2.select',kind='button_reply'))
        raw=self.raw(handoff_module.code(self.offer_v2,'accept',base.KEY),'wamid.nxw2.accept',kind='button_reply')
        self.acceptance=Confirmation(raw,base.SENDER,self.contact(base.SENDER),
                                    json.dumps(self.offer_v2),'nxw2-slot')
        return self.last_selection

    def deliver_confirmation(self,turn=None):
        turn=turn or self.last_selection
        if not turn:raise AssertionError('Selection required')
        self.refresh()
        with self.gate.operation(kind='request'),patch.object(sender.urllib.request,'build_opener',return_value=self):
            result=sender.send_prepared_reply_once(self.env,clinic_id=self.clinic,
                sender=turn['sender'],event_digest=turn['event_digest'],waitlist_bridge=self.bridge)
        if result.get('meta_accepted') is not True:raise AssertionError('Synthetic second send not accepted')
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':
            {'messaging_product':'whatsapp','metadata':{'phone_number_id':base.PHONE},'statuses':
             [{'recipient_id':base.SENDER,'id':SECOND_PROVIDER,'status':'delivered'}]}}]}]}).encode()
        self.ingest(raw)  # Actual signature verification and correlated receipt SQL.
        self.refresh()  # Genuine persisted READ after selection, before confirm.
        # Positive input is generated only AFTER its second prompt's signed
        # receipt and READ. The earlier raw remains useful only to the negative
        # missing-receipt case, and is not silently reused as causal evidence.
        raw=self.raw(handoff_module.code(self.offer_v2,'accept',base.KEY),
                     'wamid.nxw2.accept',kind='button_reply')
        self.acceptance=Confirmation(raw,base.SENDER,self.contact(base.SENDER),
                                    json.dumps(self.offer_v2),'nxw2-slot')
        return result

    def open(self,request,timeout):
        if request.get_method()!='POST' or timeout!=10:raise AssertionError('Unexpected fake transport')
        with self.connect() as db:
            row=db.execute('SELECT delivery_state FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s',
                (self.clinic,self.last_selection['event_digest'])).fetchone()
        if row!=('attempted',):raise AssertionError('Sender claim must commit before HTTP')
        self.http_calls.append(json.loads(request.data))
        class Response:
            status=200
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,limit):return json.dumps({'messages':[{'id':SECOND_PROVIDER}]}).encode()
        return Response()

    def accept(self,raw=None):
        value=self.acceptance if raw is None else raw
        if value is None:raise AssertionError('Selection required')
        # Never refresh inside this path: concurrent attempts retain the same
        # already-persisted fresh READ; actual shared lock/CAS decides winner.
        with self.gate.operation(kind='request'):
            return self.ingest(value.raw if isinstance(value,Confirmation) else value)

    def snapshot(self):
        value=super().snapshot()
        with self.connect() as db:
            for table in ('nexus_family_waitlist_entries','nexus_family_waitlist_vacancies',
                          'nexus_family_waitlist_preparations','nexus_family_waitlist_handoffs',
                          'nexus_family_waitlist_confirmation_dispatch','nexus_family_pilot_audit',
                          'nexus_family_calendar_selections','nexus_family_calendar_revalidations'):
                value[table]=db.execute('SELECT * FROM '+table+' ORDER BY 1,2').fetchall()
        return value
