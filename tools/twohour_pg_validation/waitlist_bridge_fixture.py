"""Disposable PG fixture only. No database/network operation occurs on import.
Historical CREATE and first offer delivery are seeded; cancellation/ledger/handoff
and bridge use actual product SQL. Only READ/config and HTTP are test doubles.
"""
import ast,copy,hashlib,hmac,json,os,subprocess,threading,types
from pathlib import Path
from contextlib import contextmanager,ExitStack
from datetime import timedelta
from unittest.mock import patch
import psycopg
from test_activation_acl_pg import acknowledge,validate,owner,runtime,DSN,OWNER,ROLE,insert
import test_activation_acl_pg as acl
import test_waitlist_ledger_pg as original_ledger
from nexus_adaptacao import family_pilot_pg as pilot,family_pilot_send_once as sender
from nexus_adaptacao import family_pilot_receipts as receipts,google_service_scram_pg as service
from nexus_adaptacao import family_waitlist_handoff_pg as hm
from nexus_adaptacao.family_waitlist_confirmation_bridge import FamilyWaitlistConfirmationBridge
from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
from nexus_adaptacao.integration_envelope import inspect_signed_webhook
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
CLINIC='nexus-piloto';RUN='fullflow-run-0001';GROUP=b'x'*32
KEY=b'fictional-local-digest-key-1234567890';SECRET=b'fictional-local-meta-secret-1234567890'
PHONE='1368227223044885';SENDER='5511888888888'
CONTACT=pilot._digest(KEY,'family_contact',CLINIC,SENDER)
PROVIDER='wamid.fixture-confirmation';FIRST_PROVIDER='wamid.fixture-first'
OWNER_URI='postgresql://fixture_private_owner:fixture-local-only@127.0.0.1:55449/nexus_test?hostaddr=127.0.0.1&connect_timeout=5&sslmode=disable&options='
RUNTIME_URI=OWNER_URI.replace('fixture_private_owner:','nexus_pilot_runtime_v1:')
TABLES=('nexus_family_waitlist_handoffs','nexus_family_waitlist_confirmation_dispatch')
INSERT_COLUMNS={TABLES[0]:'clinic_id,run_id,operation_id,contact_digest,offer_id,offer_json,session_sha,selection_payload,expires_at',TABLES[1]:'clinic_id,run_id,operation_id,selection_event,contact_digest,source_time,payload_sha,expires_at,generation'}
HANDOFF_UPDATE='state,selection_event,selection_delivery_event,selection_provider_ref,selected_at,acceptance_payload,acceptance_event,acceptance_delivery_event,acceptance_provider_ref,accepted_at,acceptance_read_ref'


def rows(q,p=()):
    acknowledge()
    with owner() as c:return c.execute(q,p).fetchall()


def adapted_fixture(path,digest,count,name):
    """Only exact clinic literal changes in pinned TEST code; no product edits.
    Round-trip AST equality proves no other transformed node. Separate namespace
    avoids mutating published fixture globals used by other suites.
    """
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=digest:raise PermissionError('Fixture pin changed')
    tree=ast.parse(raw,filename=str(path));original=ast.dump(tree,include_attributes=False)
    nodes=[n for n in ast.walk(tree) if isinstance(n,ast.Constant) and n.value=='clinic']
    if len(nodes)!=count:raise PermissionError('Fixture adaptation count changed')
    for node in nodes:node.value=CLINIC
    compiled=compile(tree,str(path),'exec')
    for node in nodes:node.value='clinic'
    if ast.dump(tree,include_attributes=False)!=original:raise AssertionError('Unexpected AST delta')
    module=types.ModuleType(name);module.__file__=str(path)
    exec(compiled,module.__dict__)
    return module


def fixture_modules():
    base=adapted_fixture(HERE/'fullflow_fixture/manual_cancel_pg16.py','435b9a4a138b91b7790a7813dcad551b22f8057e2351f45ab8958baa07422977',20,'isolated_bridge_cancel_fixture')
    ledger=adapted_fixture(HERE/'test_waitlist_ledger_pg.py','da90084133cd4ec9a2d59b08ad9131c04211cb87eb08b30456a0f12cbaa91e56',1,'isolated_bridge_ledger_fixture')
    base.connect=owner;ledger.base=base
    return ledger


def review_sql(path,commit):
    acknowledge()
    with owner() as c:validate(c,OWNER)
    raw=path.read_text()
    if not raw.rstrip().endswith('ROLLBACK;'):raise AssertionError('Review rollback missing')
    if commit:
        index=raw.rfind('ROLLBACK;');raw=raw[:index]+'COMMIT;'+raw[index+9:]
    env={k:v for k,v in os.environ.items() if not k.startswith('PG')}
    result=subprocess.run(['psql','-X','-q',psycopg.conninfo.make_conninfo(DSN,user=OWNER),'-v','ON_ERROR_STOP=1','-v','private_owner='+OWNER,'-v','pilot_clinic='+CLINIC,'-v','pilot_run='+RUN],input=raw,text=True,capture_output=True,env=env,timeout=35)
    if result.returncode:raise AssertionError('Review SQL failed: '+result.stderr[-1200:])


def install_preparation():review_sql(ROOT/'nexus_integrado/sql/family_waitlist_preparation_REVIEW_ONLY.sql',True)
def install(commit=True):
    for name in ('family_waitlist_audit_outcome_REVIEW_ONLY.sql','family_waitlist_handoff_REVIEW_ONLY.sql','family_waitlist_confirmation_dispatch_REVIEW_ONLY.sql'):
        review_sql(ROOT/'nexus_integrado/sql'/name,commit)


def grants():
    """Explicit fixture-only proposal; no deployment ACL claim.
    Existing baseline roles/privileges are retained; new grants are column-only.
    Existing activation ACL receives only fictional target DB/user/TLS changes.
    """
    acknowledge()
    with owner() as c:validate(c,OWNER)
    # Actual existing reviewed ACL, using original clinic pin (nexus-piloto).
    raw=acl.rendered_acl(True).replace("AND :'approved_clinic_id'='clinic'","AND :'approved_clinic_id'='nexus-piloto'")
    env={k:v for k,v in os.environ.items() if not k.startswith('PG')}
    result=subprocess.run(['psql','-X','-q',psycopg.conninfo.make_conninfo(DSN,user=OWNER),'-v','ON_ERROR_STOP=1','-v','approved_clinic_id='+CLINIC,'-v','approved_run_id='+RUN,'-v','approved_group_hex='+GROUP.hex()],input=raw,text=True,capture_output=True,env=env,timeout=35)
    if result.returncode:raise AssertionError('Existing fixture ACL failed: '+result.stderr[-1200:])
    original_ledger.proposed_fixture_acl()
    with owner() as c:
        validate(c,OWNER)
        for table,columns in INSERT_COLUMNS.items():
            c.execute('GRANT SELECT ON '+table+' TO '+ROLE)
            c.execute('GRANT INSERT('+columns+') ON '+table+' TO '+ROLE)
        c.execute('GRANT UPDATE('+HANDOFF_UPDATE+') ON '+TABLES[0]+' TO '+ROLE)
        # Existing reviewed reply-ref INSERT scope, not any extra receipt grant.
        c.execute('GRANT INSERT(clinic_id,provider_ref,event_digest) ON nexus_family_reply_refs TO '+ROLE)
        c.execute('ALTER TABLE nexus_family_reply_refs ENABLE ROW LEVEL SECURITY')
        c.execute('CREATE POLICY bridge_fixture_refs_read ON nexus_family_reply_refs FOR SELECT TO '+ROLE+' USING(true)')
        c.execute("CREATE POLICY bridge_fixture_refs_insert ON nexus_family_reply_refs FOR INSERT TO "+ROLE+" WITH CHECK(clinic_id='nexus-piloto' AND EXISTS(SELECT 1 FROM nexus_family_pilot_events e WHERE e.clinic_id=nexus_family_reply_refs.clinic_id AND e.event_digest=nexus_family_reply_refs.event_digest AND e.delivery_state IN ('attempted','accepted','unknown')))")


class Fixture:
    def __init__(self,window_remaining=None):
        acknowledge();self.ledger_module=fixture_modules()
        if window_remaining is not None:
            if type(window_remaining) is not int or not 8<=window_remaining<=60:
                raise ValueError('Bounded fixture window required')
            # Only the isolated historical fixture is parameterized. Its actual
            # seed writes a two-hour history ending this many seconds after now;
            # all product deadlines still derive from the real PostgreSQL clock.
            original=self.ledger_module.base.Case
            class WindowCase(original):
                def __init__(self):
                    super().__init__();self.window_remaining=window_remaining
            self.ledger_module.base.Case=WindowCase
        self.f=self.ledger_module.Fixture(install=False)
        self.ledger=self.f;self.contact=CONTACT;self.operation=self.f.op;self.http_calls=0;self.timeout=False;self.fail_ack=False
        self.after_record=None;self.before_http=None;self.http_lock=threading.Lock();self.last_event=None
        f=self.f;old=f.provider
        class Provider:
            _current_read_authority=old._current_read_authority
            connect=old.connect
            _config=old._config
            @contextmanager
            def __call__(self,clinic,contact):
                with old(clinic,contact) as scope:
                    scope.check=lambda cur,binding: True # explicit synthetic fresh READ result
                    yield scope
        f.provider=Provider();f.adapter.provider=f.provider
        f.join(CONTACT)
        with owner() as c:
            insert(c,'nexus_family_pilot_sessions',dict(clinic_id=CLINIC,contact_digest=CONTACT,stage='slots',motive=pilot.MOTIVE['1'],visit_kind=pilot.VISIT['1'],exams=pilot.EXAMS['2']))
        if f.adapter.tick()!=1:raise AssertionError('Fixture preparation not produced')
        self.handoff=hm.FamilyWaitlistHandoffPG(waitlist=f.adapter,digest_key=KEY,enabled=True)
        f.adapter._handoff=self.handoff
        if self.handoff.tick()!=1:raise AssertionError('Fixture handoff not produced')
        self.offer=json.loads(rows('SELECT offer_json FROM '+TABLES[0])[0][0])
        self._seed_first_delivery()
        with owner() as c:
            c.execute("INSERT INTO nexus_pilot_refresh_v1.fences(group_id,clinic_id,run_id,generation,state,authority_until,read_refresh_authorized,write_refresh_authorized,refresh_ready_until) SELECT %s,clinic_id,active_run_id,1,'RUNNING',closes_at,TRUE,TRUE,least(closes_at,clock_timestamp()+interval '5 minutes') FROM nexus_family_pilot_window WHERE clinic_id=%s",(GROUP,CLINIC))
        self.gate=PostgresPilotRefreshFence(connect=runtime,group_id=GROUP,clinic_id=CLINIC,run_id=RUN,principal=ROLE,enabled=True)
        self.bridge=FamilyWaitlistConfirmationBridge(handoff=self.handoff,admission=self.gate,enabled=True)
        # Setup finished; every bridge/pre-HTTP provider connection uses runtime.
        f.provider.connect=runtime
        self.calendar_adapter=FamilyCalendarWritePG(owner,f.provider,lambda *a:None,enabled=True)
        self.env={k:'1' for k in ('NEXUS_META_FAMILY_PILOT_ENABLED','NEXUS_META_FAMILY_PILOT_SEND_ENABLED','NEXUS_META_FAMILY_SEND_APPROVED','NEXUS_META_FAMILY_INTERACTIVE_BUTTONS_ENABLED','NEXUS_FAMILY_MULTI_ROLE_APPROVED')}
        self.env.update(NEXUS_FAMILY_SEND_ALLOWED_ROLE='PAI',NEXUS_FAMILY_SEND_ALLOWED_ROLES='PAI,MAE',NEXUS_META_TEST_PHONE_NUMBER_ID=PHONE,NEXUS_META_EVENT_DIGEST_KEY=KEY.decode(),NEXUS_META_ACCESS_TOKEN='fixture-only-'+('x'*40),NEXUS_META_GRAPH_VERSION='v24.0',NEXUS_META_POSTGRES_DSN=RUNTIME_URI)

    def _seed_first_delivery(self):
        # No proactive emitter exists: explicitly seed ONLY its historical input.
        plan=hm.payload(self.offer,'select',KEY);event='d'*64
        ref=receipts._identity(clinic_id=CLINIC,phone_id=PHONE,sender_digest=CONTACT,provider_id=FIRST_PROVIDER,digest_key=KEY)
        with owner() as c:
            insert(c,'nexus_family_pilot_events',dict(clinic_id=CLINIC,event_digest=event,sender_digest=CONTACT,reply_text=plan['text'],reply_payload=psycopg.types.json.Jsonb(plan),delivery_state='accepted'))
            insert(c,'nexus_family_reply_refs',dict(clinic_id=CLINIC,provider_ref=ref,event_digest=event))
            insert(c,'nexus_family_reply_receipts',dict(clinic_id=CLINIC,provider_ref=ref,provider_state='delivered'))
        self.first_event=event;self.first_ref=ref

    def admission(self):return self.gate.operation(kind='request')

    def raw(self,body=None,identity='wamid.fixture-select',timestamp='current',status=None):
        value={'messaging_product':'whatsapp','metadata':{'phone_number_id':PHONE}}
        if status:value['statuses']=[{'recipient_id':SENDER,'id':identity,'status':status}]
        else:
            msg={'from':SENDER,'id':identity,'type':'interactive','interactive':{'type':'button_reply','button_reply':{'id':body or hm.code(self.offer,'select',KEY)}}}
            if timestamp is not None:
                msg['timestamp']=str(int(rows('SELECT clock_timestamp()')[0][0].timestamp())) if timestamp=='current' else timestamp
            value['messages']=[msg]
        return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':value}]}]}).encode()

    def refresh(self):return self.f.refresh(CLINIC,self.f.adapter.active)

    def ingest(self,raw,signature=None):
        signature=signature if signature is not None else 'sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        route=inspect_signed_webhook(raw,signature,app_secret=SECRET,clinic_phone_ids={CLINIC:PHONE})
        if route.get('signature_verified') is not True:raise PermissionError('Fixture signature not verified')
        return pilot.ingest_pilot_message(raw,clinic_id=CLINIC,digest_key=KEY,test_phone_number_id=PHONE,dsn=RUNTIME_URI,offer_ttl_seconds=300,calendar_enabled=True,calendar_provider=self.f.provider,calendar_adapter=self.calendar_adapter,waitlist_adapter=self.f.adapter,waitlist_handoff=self.handoff,waitlist_bridge=self.bridge)

    def select(self,**kwargs):
        self.refresh();return self.ingest(self.raw(**kwargs))

    def send(self,turn):
        self.last_event=turn['event_digest']
        return sender.send_prepared_reply_once(dict(self.env),clinic_id=CLINIC,sender=turn['sender'],event_digest=turn['event_digest'],waitlist_bridge=self.bridge,pre_http_check=self.before_http)

    def status(self,value='delivered',signature=None):
        return self.ingest(self.raw(identity=PROVIDER,status=value),signature=signature)

    def accept(self):
        self.refresh();return self.ingest(self.raw(body=hm.code(self.offer,'accept',KEY),identity='wamid.fixture-accept'))

    @contextmanager
    def io(self):
        fixture=self
        @contextmanager
        def connect(uri,**kwargs):
            acknowledge()
            if uri not in (OWNER_URI,RUNTIME_URI):raise AssertionError('Unexpected fixture DSN')
            factory=owner if uri==OWNER_URI else runtime
            with factory() as c:
                validate(c,OWNER if uri==OWNER_URI else ROLE)
                c.execute("SET LOCAL statement_timeout='15s';SET LOCAL lock_timeout='12s'")
                yield c
            if fixture.fail_ack and uri==RUNTIME_URI:
                fixture.fail_ack=False;raise OSError('Synthetic lost COMMIT acknowledgement')
        with patch.object(service,'connect_service',side_effect=connect),patch.object(sender.urllib.request,'build_opener',return_value=self):yield

    def open(self,request,timeout):
        if request.get_method()!='POST' or timeout!=10:raise AssertionError('Unexpected fake HTTP request')
        if rows('SELECT delivery_state FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s',(CLINIC,self.last_event))!=[('attempted',)]:raise AssertionError('Claim must commit before HTTP')
        with self.http_lock:self.http_calls+=1
        self.wire=json.loads(request.data)
        if self.timeout:raise TimeoutError('Synthetic HTTP uncertainty; no provider request')
        class Response:
            status=200
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def read(self,limit):return json.dumps({'messages':[{'id':PROVIDER}]}).encode()
        return Response()
