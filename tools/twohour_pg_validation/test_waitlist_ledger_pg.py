"""Six future real-PG ledger cases; no server/CI/provider launched here.
Synthetic READ/config authority; actual ledger SQL, class and occupancy projection.
"""
import hashlib,json,os,subprocess,sys,threading,time,unittest
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT/'nexus_integrado'),str(HERE/'fullflow_fixture')]
import psycopg
from psycopg import sql
import test_activation_acl_pg as acl
from test_activation_acl_pg import acknowledge,validate,conn,owner,runtime,DSN,OWNER,ROLE,insert,ident
import manual_cancel_pg16 as base
from nexus_adaptacao import family_waitlist_pg as product
from nexus_adaptacao.family_calendar_write_pg import BookingBinding
from nexus_adaptacao.calendar_write_candidate import WriteIntent
RUN='fullflow-run-0001';CLINIC='clinic';CONFIG='a'*64
TABLES=tuple('nexus_family_waitlist_'+n for n in ('entries','vacancies','preparations'))
DDL=ROOT/'nexus_integrado/sql/family_waitlist_preparation_REVIEW_ONLY.sql'

def verify_sources():
    data=json.loads((HERE/'waitlist_ledger_manifest.json').read_text())
    for name,digest in data['required_sha256'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:raise PermissionError('Fixture source changed: '+name)

def reset():
    acknowledge();verify_sources();acl.reset() # setup only, no previous tests
    with owner() as c:
        validate(c,OWNER);c.commit();c.autocommit=True
        raw=(ROOT/'nexus_integrado/sql/family_cancel_after_reschedule_REVIEW_ONLY.sql').read_text()
        assert raw.rstrip().endswith('ROLLBACK;')
        index=raw.rfind('ROLLBACK;');c.execute(raw[:index]+'COMMIT;'+raw[index+9:])

def migration(commit):
    acknowledge()
    with owner() as c:validate(c,OWNER)
    raw=DDL.read_text();assert raw.rstrip().endswith('ROLLBACK;')
    if commit:
        index=raw.rfind('ROLLBACK;');raw=raw[:index]+'COMMIT;'+raw[index+9:]
    env={k:v for k,v in os.environ.items() if not k.startswith('PG')}
    result=subprocess.run(['psql','-X','-q',psycopg.conninfo.make_conninfo(DSN,user=OWNER),'-v','ON_ERROR_STOP=1','-v','private_owner='+OWNER,'-v','pilot_clinic='+CLINIC,'-v','pilot_run='+RUN],input=raw,text=True,capture_output=True,env=env,timeout=35)
    if result.returncode:raise AssertionError('Fixture DDL rejected: '+result.stderr[-1200:])

def rows(q,p=()):
    with owner() as c:return c.execute(q,p).fetchall()

def ledger():return [rows('SELECT * FROM '+table+' ORDER BY 1,2,3') for table in TABLES]

INSERT_COLUMNS={
 'entries':'clinic_id,run_id,contact_digest,source_event,action,config_sha,calendar_id,professional_id,unit_id,service_id',
 'vacancies':'clinic_id,run_id,operation_id,booking_id,booking_revision,calendar_id,professional_id,unit_id,service_id,starts_at,ends_at,source_digest',
 'preparations':'clinic_id,run_id,operation_id,contact_digest,source_event,slot_digest,binding_json,expires_at'}
def proposed_fixture_acl():
    """Explicit fixture implementation of COMMENTED proposal, NOT live SQL."""
    with owner() as c:
        validate(c,OWNER)
        c.execute('GRANT USAGE ON SCHEMA public TO nexus_pilot_runtime_v1')
        for suffix,columns in INSERT_COLUMNS.items():
            table='nexus_family_waitlist_'+suffix
            c.execute('GRANT SELECT ON '+table+' TO nexus_pilot_runtime_v1')
            c.execute('GRANT INSERT('+columns+') ON '+table+' TO nexus_pilot_runtime_v1')
            mutable='state,withdrawal_event' if suffix=='entries' else 'state'
            c.execute('GRANT UPDATE('+mutable+') ON '+table+' TO nexus_pilot_runtime_v1')
        sequence=c.execute("SELECT pg_get_serial_sequence('nexus_family_waitlist_entries','sequence')").fetchone()[0]
        c.execute(sql.SQL('GRANT USAGE ON SEQUENCE {} TO {}').format(ident(sequence),sql.Identifier(ROLE)))
    return sequence

def ensure_fixture_contact(c,contact):
    """Respect real per-clinic role PK; never hide a registration collision."""
    existing=c.execute('SELECT role,consent_confirmed FROM nexus_family_pilot_contacts WHERE clinic_id=%s AND contact_digest=%s',(CLINIC,contact)).fetchone()
    if existing is not None:
        if existing[0] not in product.ROLES or existing[1] is not True:
            raise AssertionError('Fixture contact authority changed')
        return existing[0]
    used={r[0] for r in c.execute('SELECT role FROM nexus_family_pilot_contacts WHERE clinic_id=%s',(CLINIC,)).fetchall()}
    role=next((role for role in ('MAE','IRMA','ESPOSA') if role not in used),None)
    if role is None:raise AssertionError('No unused fictitious family role')
    c.execute('INSERT INTO nexus_family_pilot_contacts(clinic_id,role,contact_digest,consent_confirmed) VALUES(%s,%s,%s,TRUE)',(CLINIC,role,contact))
    actual=c.execute('SELECT role,contact_digest,consent_confirmed FROM nexus_family_pilot_contacts WHERE clinic_id=%s AND contact_digest=%s',(CLINIC,contact)).fetchone()
    if actual!=(role,contact,True):raise AssertionError('Fixture registration not acknowledged')
    return role

class InstrumentCursor:
    def __init__(self,cur,f):self.raw,self.f=cur,f
    def __getattr__(self,key):return getattr(self.raw,key)
    def execute(self,q,p=None):
        self.raw.execute(q,p)
        if isinstance(q,str) and q.lstrip().startswith('INSERT INTO nexus_family_waitlist_preparations') and self.f.after_insert:
            self.f.after_insert(self.raw)
        return self
    def close(self):self.raw.close()
class InstrumentConnection:
    def __init__(self,c,f):self.raw,self.f=c,f
    def __getattr__(self,key):return getattr(self.raw,key)
    def cursor(self):return InstrumentCursor(self.raw.cursor(),self.f)

class Fixture:
    def __init__(self,install=True):
        if install:migration(True)
        self.case=base.Case();self.case.seed() # Applied CREATE is explicit synthetic baseline.
        self.active=True;self.fail_read=False;self.fail_ack=False;self.after_insert=None
        self.reads=0;self.started=None;self.evidence='fixture-read';self.pids={};self.mutex=threading.Lock()
        self.config=NS(clinic_id=CLINIC,calendar_id='calendar',practitioner=NS(professional_id='professional'),unit_id='unit',service=NS(service_id='service'))
        self.configuration=(self.config,'fixture-config',CONFIG)
        f=self
        class Authority:
            _binding=()
            def __call__(self,*args):return True # explicit fake READ authority
        class Provider:
            _current_read_authority=Authority()
            connect=lambda self:f.connect()
            def _config(self,cur,clinic):assert clinic==CLINIC;return f.configuration
            @contextmanager
            def __call__(self,clinic,contact):
                assert clinic==CLINIC
                class Scope:
                    def begin(self,cur):f.begin(cur)
                    def _load(self,cur,for_offer):
                        now=cur.execute('SELECT clock_timestamp()').fetchone()[0]
                        return f.config,CONFIG,f.evidence,f.started,None,now
                    def options(self,cur):
                        start,end=f.slot
                        i=WriteIntent(CLINIC,'calendar','professional','unit','fixture-next-booking','fixture-next-create','create',start,end)
                        return (('fixture-choice',BookingBinding(i,'fixture-slot',contact,'0'*64,'0'*64,'fixture-revision',f.evidence)),)
                yield Scope()
        self.provider=Provider();self.adapter=self.fresh()
        self.case.engine._waitlist_release=self.adapter.record_release
        self.case.confirm();outcome=self.case.run();assert outcome.state=='applied'
        self.op=self.case.op
        self.slot=rows('SELECT starts_at,ends_at FROM nexus_family_waitlist_vacancies')[0]
        self.initial_events=rows('SELECT count(*) FROM nexus_family_pilot_events')[0][0]
        self.cancel_http=tuple(self.case.http)
    def fresh(self):return product.FamilyWaitlistPG(provider=self.provider,clinic=CLINIC,run_id=RUN,still_active=lambda:self.active,refresh=self.refresh,enabled=True)
    @staticmethod
    def begin(cur):cur.execute(product.SHARED_OCCUPANCY_LOCK_SQL,(product.occupancy_lock_key(CLINIC,'professional'),))
    @contextmanager
    def connect(self):
        with psycopg.connect(DSN,user=OWNER,options='-c statement_timeout=15000 -c lock_timeout=12000') as c:
            with self.mutex:self.pids.setdefault(threading.current_thread().name,[]).append(c.info.backend_pid)
            yield InstrumentConnection(c,self)
            prepared=c.execute('SELECT EXISTS(SELECT 1 FROM nexus_family_waitlist_preparations)').fetchone()[0]
        if self.fail_ack and prepared:self.fail_ack=False;raise OSError('synthetic committed ACK lost')
    def refresh(self,clinic,active):
        assert clinic==CLINIC and active()
        if self.fail_read:raise TimeoutError('synthetic READ unavailable')
        with owner() as c:self.started=c.execute('SELECT clock_timestamp()').fetchone()[0]
        self.reads+=1;return self.evidence
    def source(self,contact,event=None):
        event=event or contact
        with owner() as c:
            ensure_fixture_contact(c,contact)
            c.execute("INSERT INTO nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text,delivery_state) VALUES(%s,%s,%s,'','none') ON CONFLICT DO NOTHING",(CLINIC,event,contact))
            if c.execute('SELECT sender_digest FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s',(CLINIC,event)).fetchone()!=(contact,):
                raise AssertionError('Fixture event provenance collision')
        return event
    def join(self,contact,event=None):
        event=self.source(contact,event)
        with owner() as c:
            # Preserve real ingest's outer lock: occupancy BEFORE patient rows.
            self.begin(c.cursor());self.adapter.record_action(c.cursor(),clinic=CLINIC,contact=contact,event=event,action=product.JOIN)
        return contact
    def attempted_create(self,contact):
        # Valid synthetic in-flight journal, using the real staged->attempted
        # state transition, NOT the nonexistent journal state 'claimed'.
        event=self.source(contact);start,end=self.slot
        intent=WriteIntent(CLINIC,'calendar','professional','unit','inflight-booking','inflight-create','create',start,end)
        with owner() as c:
            now=c.execute('SELECT clock_timestamp()').fetchone()[0]
            offer=json.dumps(dict(clinic=CLINIC,contact=contact,v=1,id='A'*32,
                created=now.isoformat(),ttl_seconds=300,
                expires=(now+timedelta(seconds=300)).isoformat(),
                options=[['inflight-slot','Synthetic inflight slot']]),sort_keys=True,separators=(',',':'))
            # Use the actual offer validator, not a looser fixture-only regex.
            if base.pilot._read_offer({'offer_snapshot':offer},CLINIC,contact,now) is None:
                raise AssertionError('Invalid fixture confirmation offer')
            binding=BookingBinding(intent,'inflight-slot',contact,event,hashlib.sha256(offer.encode()).hexdigest(),'fixture-map','fixture-read')
            role=ensure_fixture_contact(c,contact)
            insert(c,'nexus_family_pilot_bookings',dict(clinic_id=CLINIC,slot_id='inflight-slot',contact_digest=contact,role=role,motive='fixture',visit_kind='fixture',exams='fixture',confirmation_event_digest=event,confirmation_offer_snapshot=offer))
            insert(c,'nexus_family_calendar_writes',dict(clinic_id=CLINIC,operation_id=intent.operation_id,booking_id=intent.booking_id,slot_id='inflight-slot',contact_digest=contact,source_event_digest=event,binding_json=product._encode(binding),fingerprint=intent.fingerprint,state='staged'))
            c.execute("UPDATE nexus_family_calendar_writes SET state='attempted',revision=1,attempted_at=clock_timestamp() WHERE operation_id=%s",(intent.operation_id,))
        assert rows('SELECT active FROM morpheus_changes_v1.bookings WHERE booking=%s',(intent.booking_id,))==[]
    def effects(self):
        return (rows('SELECT * FROM morpheus_changes_v1.bookings'),rows('SELECT * FROM morpheus_changes_v1.operations'),rows('SELECT * FROM morpheus_changes_v1.applied_events'),rows('SELECT event_digest,reply_text,delivery_state FROM nexus_family_pilot_events ORDER BY event_digest'),tuple(self.case.http))

class WaitlistLedgerPG(unittest.TestCase):
    def setUp(self):reset()
    def test_01_default_rollback_actual_release_fks_immutability(self):
        migration(False)
        for table in TABLES:self.assertEqual(rows('SELECT to_regclass(%s)',(table,)),[(None,)])
        f=Fixture();f.join('f'*64);self.assertEqual(f.adapter.tick(),1)
        self.assertEqual(rows('SELECT booking_revision FROM nexus_family_waitlist_vacancies'),[(1,)])
        f.join('b'*64);f.source('c'*64)
        before=ledger()
        for table in TABLES:
            for statement in ('DELETE FROM '+table,'TRUNCATE '+table+' CASCADE','UPDATE '+table+" SET run_id='foreign'"):
                with self.subTest(statement=statement),self.assertRaises(psycopg.errors.RaiseException):
                    with owner() as c:c.execute(statement)
        self.assertEqual(ledger(),before)
        for event,run in (('e'*64,RUN),('c'*64,'absent-run')):
            with self.subTest(run=run),self.assertRaises(psycopg.errors.ForeignKeyViolation):
                with owner() as c:
                    c.execute('INSERT INTO nexus_family_waitlist_entries('+INSERT_COLUMNS['entries']+') VALUES(%s,%s,%s,%s,\'join\',%s,\'calendar\',\'professional\',\'unit\',\'service\')',(CLINIC,run,'c'*64,event,CONFIG))
        for suffix in ('vacancies','preparations'):
            columns=INSERT_COLUMNS[suffix].split(',');table='nexus_family_waitlist_'+suffix
            values=list(rows('SELECT '+','.join(columns)+' FROM '+table)[0])
            values[columns.index('operation_id')]='9'*64
            if suffix=='preparations':
                values[columns.index('contact_digest')]='b'*64;values[columns.index('source_event')]='b'*64
            with self.subTest(foreign_receipt_or_vacancy=suffix),self.assertRaises(psycopg.errors.ForeignKeyViolation):
                with owner() as c:c.execute('INSERT INTO '+table+' ('+','.join(columns)+') VALUES ('+','.join(['%s']*len(columns))+')',values)
        self.assertEqual(ledger(),before)
    def test_02_explicit_fixture_acl_column_only_rls_and_identity_sequence(self):
        f=Fixture();f.source('f'*64)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with runtime() as c:c.execute('SELECT * FROM nexus_family_waitlist_entries')
        sequence=proposed_fixture_acl()
        def write(clinic=CLINIC,run=RUN):
            with runtime() as c:c.execute('INSERT INTO nexus_family_waitlist_entries('+INSERT_COLUMNS['entries']+') VALUES(%s,%s,%s,%s,\'join\',%s,\'calendar\',\'professional\',\'unit\',\'service\')',(clinic,run,'f'*64,'f'*64,CONFIG))
        write();self.assertEqual(rows('SELECT state FROM nexus_family_waitlist_entries'),[('active',)])
        for clinic,run in (('foreign',RUN),(CLINIC,'foreign')):
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):write(clinic,run)
        for table in TABLES:
            for q in ('DELETE FROM '+table,'TRUNCATE '+table,'UPDATE '+table+" SET run_id='foreign'"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    with runtime() as c:c.execute(q)
        with runtime() as c:
            self.assertEqual(c.execute('SELECT has_sequence_privilege(current_user,%s,\'USAGE\'),has_sequence_privilege(current_user,%s,\'UPDATE\')',(sequence,sequence)).fetchone(),(True,False))
            for table in TABLES:self.assertEqual(c.execute("SELECT has_table_privilege(current_user,%s,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER'),has_any_column_privilege(current_user,%s,'UPDATE WITH GRANT OPTION,INSERT WITH GRANT OPTION')",(table,table)).fetchone(),(False,False))
    def test_03_fifo_concurrent_tick_observed_database_lock_one_preparation(self):
        f=Fixture();f.join('f'*64);f.join('1'*64);before=f.effects()
        held=threading.Event();release=threading.Event();holder=[];result={}
        def pause(cur):
            holder.append(cur.connection.info.backend_pid);held.set()
            if not release.wait(10):raise AssertionError('Observer failed to release fixture lock')
        f.after_insert=pause
        def work():
            try:result[threading.current_thread().name]=f.adapter.tick()
            except Exception as exc:result[threading.current_thread().name]=type(exc).__name__
        a=threading.Thread(target=work,name='tick-a');b=threading.Thread(target=work,name='tick-b');a.start()
        try:
            self.assertTrue(held.wait(5));b.start();deadline=time.monotonic()+5;blocked=False
            while time.monotonic()<deadline:
                with f.mutex:pids=list(f.pids.get('tick-b',()))
                with owner() as c:blocked=any(holder[0] in c.execute('SELECT pg_blocking_pids(%s)',(pid,)).fetchone()[0] for pid in pids)
                if blocked:break
                time.sleep(.02)
            self.assertTrue(blocked);self.assertEqual(rows('SELECT count(*) FROM nexus_family_waitlist_preparations'),[(0,)])
        finally:
            release.set();a.join(20)
            if b.ident is not None:b.join(20)
        self.assertFalse(a.is_alive());self.assertFalse(b.is_alive());self.assertEqual(result,{'tick-a':1,'tick-b':0})
        self.assertEqual(rows('SELECT contact_digest FROM nexus_family_waitlist_preparations'),[('f'*64,)])
        self.assertEqual(rows("SELECT state FROM nexus_family_waitlist_entries WHERE contact_digest=%s",('1'*64,)),[('active',)])
        self.assertEqual(f.effects(),before)
    def test_04_parar_contact_entry_preparation_lock_order_no_deadlock(self):
        f=Fixture();first=f.join('f'*64);f.join('1'*64);self.assertEqual(f.adapter.tick(),1)
        event=f.source(first,'e'*64);stop=owner();self.addCleanup(stop.close)
        stop.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=FALSE WHERE clinic_id=%s AND contact_digest=%s',(CLINIC,first))
        # Real PARAR bypasses calendar.begin: contact -> entry -> preparation.
        saved=f.provider._config;f.provider._config=lambda *a:(_ for _ in ()).throw(AssertionError('PARAR invoked READ/config'))
        try:f.adapter.record_action(stop.cursor(),clinic=CLINIC,contact=first,event=event,action='PARAR')
        finally:f.provider._config=saved
        result=[]
        def tick():
            try:result.append(f.adapter.tick())
            except Exception as exc:result.append(type(exc).__name__)
        t=threading.Thread(target=tick,name='after-stop');t.start();blocked=False;deadline=time.monotonic()+5
        try:
            while time.monotonic()<deadline:
                with f.mutex:pids=list(f.pids.get('after-stop',()))
                with owner() as c:blocked=any(stop.info.backend_pid in c.execute('SELECT pg_blocking_pids(%s)',(pid,)).fetchone()[0] for pid in pids)
                if blocked:break
                time.sleep(.02)
            self.assertTrue(blocked)
        finally:stop.commit();t.join(20)
        self.assertFalse(t.is_alive());self.assertEqual(result,[0])
        self.assertEqual(rows('SELECT state FROM nexus_family_waitlist_preparations'),[('invalidated',)])
        self.assertEqual(rows('SELECT state FROM nexus_family_waitlist_entries WHERE contact_digest=%s',(first,)),[('left',)])
        self.assertEqual(f.fresh().tick(),0);self.assertEqual(rows('SELECT count(*) FROM nexus_family_waitlist_preparations'),[(1,)])
    def test_05_read_unknown_and_terminal_unknown_never_reopen_or_cascade(self):
        f=Fixture();f.join('f'*64);f.join('1'*64);f.attempted_create('b'*64)
        with self.assertRaises(PermissionError):f.join('b'*64)
        self.assertEqual(rows('SELECT count(*) FROM nexus_family_waitlist_entries WHERE contact_digest=%s',('b'*64,)),[(0,)])
        before=ledger();f.fail_read=True
        with self.assertRaises(TimeoutError):f.adapter.tick()
        self.assertEqual(ledger(),before);f.fail_read=False;self.assertEqual(f.adapter.tick(),1)
        with owner() as c:
            c.execute("UPDATE nexus_family_waitlist_preparations SET state='unknown'")
            c.execute("UPDATE nexus_family_waitlist_vacancies SET state='unknown'")
        terminal=ledger();self.assertEqual(f.fresh().tick(),0);self.assertEqual(ledger(),terminal)
        for table in TABLES[1:]:
            with self.assertRaises(psycopg.errors.RaiseException):
                with owner() as c:c.execute('UPDATE '+table+" SET state='prepared'")
        self.assertEqual(rows('SELECT state FROM nexus_family_waitlist_entries WHERE contact_digest=%s',('1'*64,)),[('active',)])
    def test_06_postinsert_rollback_then_lost_commit_ack_restart_no_duplicate(self):
        f=Fixture();f.join('f'*64);f.join('1'*64);before=ledger();effects=f.effects()
        f.after_insert=lambda cur:(_ for _ in ()).throw(RuntimeError('synthetic postinsert failure'))
        with self.assertRaises(RuntimeError):f.adapter.tick()
        self.assertEqual(ledger(),before);f.after_insert=None;f.fail_ack=True
        with self.assertRaises(OSError):f.adapter.tick()
        committed=ledger();self.assertEqual(len(committed[2]),1)
        self.assertEqual(f.fresh().tick(),0);self.assertEqual(ledger(),committed);self.assertEqual(f.effects(),effects)

if __name__=='__main__':
    acknowledge();verify_sources()
    with conn() as c:print('Disposable identity:',validate(c),flush=True)
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(WaitlistLedgerPG)
    if suite.countTestCases()!=6:raise SystemExit('Expected exactly six waitlist delta cases')
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
