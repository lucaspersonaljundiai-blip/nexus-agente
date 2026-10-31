"""Simulated HTTP, process and clock; no real subprocess/network/credentials."""
import hashlib,hmac,json,unittest
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
from unittest.mock import patch
from nexus_adaptacao import family_doctor_briefing_meta as m
from nexus_adaptacao.family_doctor_briefing_delivery import DoctorRecipient,PURPOSE
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher

KEY=b'synthetic-doctor-briefing-key-1234567890';PHONE='5511999999999';TOKEN='SYNTHETIC_ONLY_TOKEN_12345678901234567890'

class Processes:
    def __init__(self,test):self.test=test;self.value=None;self.ready=False;self.stopped=False;self.closed=False;self.spawned=0
    def Pipe(self,**kw):
        self.ready=False;self.stopped=False;self.closed=False
        owner=self
        class Pipe:
            def close(self):pass
            def send(self,value):owner.value=value;owner.ready=True
            def recv(self):return owner.value
            def poll(self,timeout):
                owner.test.waits.append(timeout)
                if not owner.ready:owner.test.elapsed+=timeout
                return owner.ready
        return Pipe(),Pipe()
    def Process(self,*,target,args):
        owner=self
        class Process:
            def start(self):
                owner.spawned+=1
                if not owner.test.hang or args[1].__name__!='_http_call':target(*args)
            def is_alive(self):return not owner.stopped
            def terminate(self):owner.stopped=True
            def kill(self):owner.stopped=True
            def join(self,timeout):assert timeout<=.1
            def close(self):owner.closed=True
        return Process()

class Tests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,10,30,23,tzinfo=timezone.utc);self.elapsed=0;self.waits=[];self.hang=False;self.http=[]
        digest=hmac.new(KEY,('family_contact\0clinic\0'+PHONE).encode(),hashlib.sha256).hexdigest()
        self.recipient=DoctorRecipient('clinic','professional',digest,PURPOSE,PHONE)
        cipher=EnvelopeCipher(NS(active=lambda:('synthetic-key',b'x'*32),get=lambda k:b'x'*32))
        record=dict(clinic='clinic',professional='professional',doctor_digest=digest,purpose=PURPOSE,phone=PHONE)
        envelope=cipher.seal(PURPOSE,m.locator('clinic','professional',digest),json.dumps(record).encode())
        self.row=[True,True,self.now+timedelta(hours=1),'fixture-approval','MEDICO',True,*envelope,True,
            'fixture_only_not_approved_real','pt_BR',m.BODY,'1368227223044885',[{'type':'BODY','text':m.BODY}]]
        owner=self
        class Cursor:
            def execute(self,sql,args):
                assert args==('clinic','professional',digest,PURPOSE)
            def fetchone(self):return tuple(owner.row)
            def close(self):pass
        @contextmanager
        def connect():yield NS(cursor=Cursor)
        self.custody=m.DoctorBriefingCustodyPG(connect=connect,cipher=cipher,digest_key=KEY,clock=lambda:self.now,enabled=True)
        self.processes=Processes(self)
        proxy=m.ProcessDoctorCustody(factory=lambda:self.custody,process_context=self.processes,clock=lambda:self.elapsed,enabled=True)
        self.transport=m.DoctorMetaTemplateTransport(custody=proxy,load_token=lambda *a:TOKEN,graph_version='v99.0',
            clock=lambda:self.now,monotonic=lambda:self.elapsed,process_context=self.processes,enabled=True)
        self.text='Motivo: avaliacao_ficticia\nConsulta: Primeira consulta\nExames: Não'
        self.response=json.dumps({'messages':[{'id':'wamid.synthetic.doctor'}]}).encode();self.status=200
        class Response:
            def __enter__(inner):inner.status=owner.status;return inner
            def __exit__(inner,*a):pass
            def read(inner,n):
                owner.elapsed+=owner.body_delay
                return owner.response[:n]
        def open_(request,timeout):
            self.http.append((request,timeout));return Response()
        self.body_delay=0
        self.opener=patch.object(m.urllib.request,'build_opener',return_value=NS(open=open_));self.opener.start();self.addCleanup(self.opener.stop)
        blocker=patch('socket.socket',side_effect=AssertionError('Real network forbidden'));blocker.start();self.addCleanup(blocker.stop)
    def send(self):return self.transport(self.recipient,self.text,timeout_seconds=5)
    def test_custody_scope_and_template_three_parameters(self):
        self.assertEqual(self.custody.resolve('clinic','professional',self.recipient.doctor_digest,PURPOSE),self.recipient)
        self.assertEqual(self.send(),'wamid.synthetic.doctor')
        request,timeout=self.http[0];body=json.loads(request.data)
        self.assertEqual(request.full_url,'https://graph.facebook.com/v99.0/1368227223044885/messages')
        self.assertEqual(body['type'],'template');self.assertEqual(body['to'],PHONE)
        self.assertEqual(body['template']['components'],[{'type':'body','parameters':[
            {'type':'text','text':'avaliacao_ficticia'},{'type':'text','text':'Primeira consulta'},{'type':'text','text':'Não'}]}])
        self.assertLessEqual(timeout,5);self.assertTrue(self.processes.closed)
        self.assertNotIn(TOKEN,repr(self.transport));self.assertNotIn(PHONE,repr(self.custody))
    def test_absent_unapproved_or_changed_template_blocks_before_http(self):
        original=list(self.row)
        for index,value in ((9,False),(10,None),(12,'extra field {{4}}'),(13,'other-phone'),(0,False),(5,False),(14,[{'type':'FOOTER','text':'extra'}])):
            self.row=list(original);self.row[index]=value
            with self.assertRaises(PermissionError):self.send()
        self.assertEqual(self.http,[]);self.assertEqual(self.processes.spawned,7)
    def test_wrong_scope_purpose_or_encrypted_destination_is_rejected(self):
        for clinic,professional,purpose in (('other','professional',PURPOSE),('clinic','other',PURPOSE),('clinic','professional','patient')):
            with self.assertRaises(PermissionError):self.custody.resolve(clinic,professional,self.recipient.doctor_digest,purpose)
        self.row[8]=b'broken-envelope'
        with self.assertRaises(PermissionError):self.send()
        self.assertEqual(self.http,[])
    def test_total_http_deadline_terminates_hung_process(self):
        self.hang=True
        self.assertIsNone(self.send());self.assertTrue(self.processes.stopped);self.assertTrue(self.processes.closed)
        self.assertLessEqual(self.elapsed,5);self.assertEqual(self.processes.spawned,3)
    def test_late_ack_is_unknown_and_no_second_http(self):
        self.body_delay=6
        self.assertIsNone(self.send());self.assertEqual(len(self.http),1)
        self.assertTrue(self.processes.closed)
    def test_invalid_or_redirect_response_is_unknown_without_retry(self):
        self.status=302
        self.assertIsNone(self.send());self.assertEqual(len(self.http),1)
        self.status=200;self.response=b'{"messages":[{"id":"wamid.fake"}],"messages":[]}'
        self.assertIsNone(self.send());self.assertEqual(len(self.http),2) # two explicit calls, no internal retry
    def test_no_freetext_or_extra_field_fallback(self):
        self.transport.enabled=False
        with self.assertRaises(PermissionError):self.send()
        self.transport.enabled=True
        self.text+='\nPrivate: never'
        with self.assertRaises(ValueError):self.send()
        self.assertEqual(self.http,[])
    def test_existing_delivery_unknown_never_retries_concrete_transport(self):
        import test_family_doctor_briefing_delivery as delivery
        f=delivery.Tests();f.setUp();self.addCleanup(f.doCleanups)
        # Reuse the real delivery adapter/DBAPI fixture; only HTTP/process are simulated.
        f.adapter.transport=self.transport
        self.hang=True
        self.assertEqual(f.deliver().state,'unknown')
        self.assertEqual(f.deliver().state,'reconciliation_required')
        self.assertEqual(self.processes.spawned,3)

    def test_secret_loader_error_is_sanitized_and_never_reaches_http(self):
        def fail(*args):raise RuntimeError(TOKEN+' '+PHONE)
        self.transport._token=fail
        with self.assertRaises(PermissionError) as error:self.send()
        self.assertNotIn(TOKEN,str(error.exception));self.assertNotIn(PHONE,str(error.exception))
        self.assertEqual(self.http,[])

    def test_concrete_delivery_requires_same_bounded_resolver(self):
        import test_family_doctor_briefing_delivery as delivery
        f=delivery.Tests();f.setUp();self.addCleanup(f.doCleanups)
        from nexus_adaptacao.family_doctor_briefing_delivery import DoctorBriefingDelivery
        with self.assertRaises(ValueError):DoctorBriefingDelivery(preparer=f.bp.adapter,
            resolve_recipient=self.custody.resolve,transport=self.transport,digest_key=KEY,enabled=True)
        adapter=DoctorBriefingDelivery(preparer=f.bp.adapter,resolve_recipient=self.transport.custody.resolve,
            transport=self.transport,digest_key=KEY,enabled=True)
        self.assertIs(adapter.transport,self.transport)
