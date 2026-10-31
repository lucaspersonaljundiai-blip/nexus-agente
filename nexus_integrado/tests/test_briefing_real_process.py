"""Real spawn/clock/process termination; synthetic HTTP and custody, NO database.
Run explicitly. No sockets, external provider, real data or credentials.
"""
import os,signal,time,json,hashlib,hmac,tempfile,unittest,multiprocessing
from pathlib import Path
from functools import partial
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
from nexus_adaptacao import family_doctor_briefing_meta as m
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_adaptacao.briefing_process import bounded_call

KEY=b'synthetic-doctor-briefing-key-1234567890';PHONE='5511999999999'
SECRET='SYNTHETIC_SECRET_MUST_NOT_APPEAR_IN_LOGS_123456789'
DIGEST=hmac.new(KEY,('family_contact\0clinic\0'+PHONE).encode(),hashlib.sha256).hexdigest()

def make_custody():
    cipher=EnvelopeCipher(NS(active=lambda:('test',b'x'*32),get=lambda _:b'x'*32))
    record=dict(clinic='clinic',professional='professional',doctor_digest=DIGEST,purpose=m.PURPOSE,phone=PHONE)
    env=cipher.seal(m.PURPOSE,m.locator('clinic','professional',DIGEST),json.dumps(record).encode())
    row=(True,True,datetime.now(timezone.utc)+timedelta(hours=1),'fixture','MEDICO',True,*env,True,
         'synthetic_template','pt_BR',m.BODY,'1368227223044885',[{'type':'BODY','text':m.BODY}])
    class Cursor:
        def execute(self,*args):pass
        def fetchone(self):return row
        def close(self):pass
    @contextmanager
    def connect():yield NS(cursor=Cursor)
    return m.DoctorBriefingCustodyPG(connect=connect,cipher=cipher,digest_key=KEY,
        clock=lambda:datetime.now(timezone.utc),enabled=True)

def slow_custody():
    print(SECRET,flush=True)
    time.sleep(10)
    return make_custody()

def token(phone,purpose):return SECRET

def slow_token(phone,purpose):
    print(SECRET,flush=True);time.sleep(10);return SECRET

def synthetic_http(mode,marker,*args):
    # This substitutes only HTTP; real supervisor uses real spawn/pipes/deadline.
    import socket
    socket.socket=lambda *a,**k:(_ for _ in ()).throw(AssertionError('No network'))
    with open(marker,'a') as f:f.write('START\n')
    print(SECRET,flush=True) # proves child output suppression
    if mode=='late':
        time.sleep(10)
        with open(marker,'a') as f:f.write('LATE_POST\n')
        return 'wamid.late'
    with open(marker,'a') as f:f.write('POST\n')
    if mode=='lost_ack':os._exit(0)
    if mode=='hung':
        signal.signal(signal.SIGTERM,signal.SIG_IGN)
        time.sleep(10)
    return 'wamid.synthetic.doctor'

class TrackedProcess:
    def __init__(self,real,owner):self.real=real;self.owner=owner
    def start(self):self.real.start();self.owner.pids.append(self.real.pid)
    def is_alive(self):return self.real.is_alive()
    def terminate(self):self.real.terminate()
    def kill(self):self.owner.kills+=1;self.real.kill()
    def join(self,timeout):self.real.join(timeout)
    def close(self):self.owner.exits.append(self.real.exitcode);self.real.close()

class Context:
    def __init__(self,mode,marker):self.real=multiprocessing.get_context('spawn');self.mode=mode;self.marker=marker;self.pids=[];self.exits=[];self.kills=0
    def get_start_method(self):return 'spawn'
    def Pipe(self,**kw):return self.real.Pipe(**kw)
    def Process(self,*,target,args):
        pipe,function,values=args
        if function is m._http_call:function=partial(synthetic_http,self.mode,self.marker)
        return TrackedProcess(self.real.Process(target=target,args=(pipe,function,values)),self)

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='briefing-real-process-');self.addCleanup(self.temp.cleanup)
        self.marker=str(Path(self.temp.name)/'synthetic-http.log')
        self.ctx=Context('success',self.marker)
        self.recipient=m.DoctorRecipient('clinic','professional',DIGEST,m.PURPOSE,PHONE)
        self.text='Motivo: avaliacao_ficticia\nConsulta: Primeira consulta\nExames: Não'
    def transport(self,factory=make_custody,loader=token):
        proxy=m.ProcessDoctorCustody(factory=factory,timeout_seconds=.8,process_context=self.ctx,enabled=True)
        return m.DoctorMetaTemplateTransport(custody=proxy,load_token=loader,graph_version='v99.0',process_context=self.ctx,enabled=True)
    def markers(self):return Path(self.marker).read_text().splitlines() if Path(self.marker).exists() else []
    def check_reaped(self):
        self.assertEqual(len(self.ctx.pids),len(self.ctx.exits))
        for pid in self.ctx.pids:
            with self.assertRaises(ProcessLookupError):os.kill(pid,0)
        self.assertFalse(any(p.pid in self.ctx.pids for p in multiprocessing.active_children()))
    def test_success_real_spawn_one_synthetic_post(self):
        self.assertEqual(self.transport()(self.recipient,self.text,timeout_seconds=3),'wamid.synthetic.doctor')
        self.assertEqual(self.markers().count('POST'),1);self.check_reaped()
    def test_slow_custody_and_token_stop_before_http(self):
        for factory,loader in ((slow_custody,token),(make_custody,slow_token)):
            started=time.monotonic()
            with self.assertRaises(PermissionError):self.transport(factory,loader)(self.recipient,self.text,timeout_seconds=1.5)
            self.assertLess(time.monotonic()-started,2)
            self.assertEqual(self.markers(),[]);self.check_reaped()
    def test_hung_ignoring_terminate_is_killed_no_retry(self):
        self.ctx.mode='hung';started=time.monotonic()
        self.assertIsNone(self.transport()(self.recipient,self.text,timeout_seconds=1.5))
        self.assertLess(time.monotonic()-started,2)
        self.assertEqual(self.markers().count('POST'),1);self.assertGreaterEqual(self.ctx.kills,1);self.check_reaped()
    def test_late_send_never_runs_after_return(self):
        self.ctx.mode='late'
        self.assertIsNone(self.transport()(self.recipient,self.text,timeout_seconds=1.5))
        self.assertIn('START',self.markers());self.check_reaped()
        self.assertNotIn('LATE_POST',self.markers()) # worker dead, cannot execute later
    def test_lost_ack_with_real_process_keeps_delivery_unknown_without_retry(self):
        import test_family_doctor_briefing_delivery as delivery
        f=delivery.Tests();f.setUp();self.addCleanup(f.doCleanups)
        self.ctx.mode='lost_ack';f.adapter.transport=self.transport()
        self.assertEqual(f.deliver().state,'unknown')
        self.assertEqual(f.deliver().state,'reconciliation_required')
        self.assertEqual(self.markers().count('POST'),1);self.check_reaped()
