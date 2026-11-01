"""Six PG16.15 delta cases. CREATE is explicitly seeded, NOT executed.
Actual PATCH and subsequent DELETE integration/claim/SQL/receipt/projection.
No local server, provider, CI or deployment is launched by this module.
"""
import hashlib,json,sys,threading,time,unittest
from pathlib import Path
from contextlib import contextmanager
from types import SimpleNamespace as NS
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT/'nexus_integrado'),str(HERE/'fullflow_fixture')]
import psycopg
from psycopg import sql
import test_activation_acl_pg as acl
from test_activation_acl_pg import acknowledge,validate,conn,owner,runtime,ROLE
import manual_cancel_pg16 as base
import manual_reschedule_pg16 as move
from nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate,TestCalendarGrant,HttpResponse,WRITE_SCOPE
from nexus_adaptacao.family_cancel_notice_pg import FamilyCancelNoticePG
from nexus_adaptacao import pilot_cancel_worker_v3 as worker
MIGRATION=ROOT/'nexus_integrado/sql/family_cancel_after_reschedule_REVIEW_ONLY.sql'


def verify_sources():
    value=json.loads((HERE/'receipt_change_v2_manifest.json').read_text())
    for name,digest in value['required_sha256'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:raise PermissionError('Fixture source mismatch: '+name)

def reset():
    acknowledge();verify_sources();acl.reset() # guarded fixture only, not old suite

def migrate(commit):
    acknowledge()
    with owner() as c:
        validate(c,acl.OWNER);c.commit();c.autocommit=True
        raw=MIGRATION.read_text();assert raw.rstrip().endswith('ROLLBACK;')
        if commit:
            at=raw.rfind('ROLLBACK;');raw=raw[:at]+'COMMIT;'+raw[at+9:]
        c.execute(raw)

def row_snapshot(query,args=()):
    with conn() as c:return c.execute(query,args).fetchall()

def preserved(case):
    return tuple(row_snapshot(q,p) for q,p in (
      ('SELECT * FROM trinity_test_booking_claim ORDER BY booking_id',()),
      ('SELECT * FROM nexus_family_calendar_writes ORDER BY operation_id',()),
      ('SELECT * FROM morpheus_changes_v1.operations WHERE operation_id=%s',(case.first_op,)),
      ('SELECT * FROM morpheus_changes_v1.applied_events WHERE operation_id=%s',(case.first_op,)),
      ('SELECT * FROM nexus_family_cancel_confirmations WHERE booking_revision=0',())))

class Case(move.Case):
    def moved(self):
        # Existing fixture explicitly INSERTs applied CREATE journal/Trinity.
        # No CREATE HTTP/executor claim is asserted by this suite.
        self.seed();self.confirm()
        outcome=super().run();assert outcome.state=='applied'
        self.first_op=self.op;self.first_button=self.button
        self.before=preserved(self);self.http=[];self.delete_timeout=False
        self.engine.cancel_enabled=True
        original=self.engine.factory;case=self
        class CancelFactory:
            _authority=original._authority
            _can_execute=staticmethod(lambda:True)
            def check_ready(self,**kw):
                assert kw['operation']=='cancel'
                return NS(valid_until=case.expiry),None
            def __call__(self,cmd,guard):
                def transport(req):
                    case.http.append(req.method)
                    # Different DB connection observes committed current claim.
                    assert row_snapshot('SELECT state FROM morpheus_changes_v1.operations WHERE operation_id=%s',(cmd.intent.operation_id,))==[('claimed',)]
                    assert row_snapshot('SELECT active,pending,revision FROM morpheus_changes_v1.bookings')==[(True,cmd.intent.operation_id,1)]
                    if req.method=='DELETE':
                        assert req.headers['If-Match']=='"new"'
                        if case.delete_timeout:raise TimeoutError('synthetic DELETE unknown')
                        return HttpResponse(204)
                    assert req.method=='GET'
                    i=cmd.intent
                    return HttpResponse(200,dict(id=i.event_id,etag='"new"',status='confirmed',summary='NEXUS - TESTE FICTICIO',start={'dateTime':i.start.isoformat()},end={'dateTime':i.end.isoformat()},extendedProperties={'private':{'nexusOwner':i.owner}}))
                grant=TestCalendarGrant('clinic','calendar','professional','unit',case.expiry,'fictional-access-token-only',(WRITE_SCOPE,),True)
                return CalendarWriteCandidate(grant,transport=transport,clock=lambda:case.now,prewrite_check=guard)
        self.engine.factory=CancelFactory()
        return self
    def confirm_current(self):
        prompt=self.ingest('CANCELAR','wamid.cancel-current')
        payload=row_snapshot('SELECT reply_payload FROM nexus_family_pilot_events WHERE event_digest=%s',(prompt['event_digest'],))[0][0]
        self.button=payload['interactive']['action']['buttons'][0]['reply']['id']
        result=self.ingest(self.button,'wamid.cancel-current-confirm',True)
        self.op=result['_private_cancel'][3]
        return self
    def run_current(self):return self.engine.run_once(clinic='clinic',contact=base.CONTACT,operation=self.op)
    def recover_current(self):return self.engine.recover(clinic='clinic',contact=base.CONTACT,operation=self.op)

class ReceiptChangeV2PG(unittest.TestCase):
    def setUp(self):reset()
    def ready(self):migrate(True);return Case().moved().confirm_current()
    def unchanged(self,c):self.assertEqual(preserved(c),c.before)
    def applied(self,c):
        self.assertEqual(row_snapshot('SELECT active,pending,revision FROM morpheus_changes_v1.bookings'),[(False,None,2)])
        self.assertEqual(row_snapshot('SELECT revision,source_booking_revision FROM morpheus_changes_v1.applied_events ORDER BY revision'),[(1,0),(2,1)])
        self.assertEqual(c.holds(),());self.unchanged(c)
    def test_01_migration_rollback_preserves_old_confirmation_and_old_binary_rejected(self):
        c=base.Case();c.seed()
        with conn() as db:
            snapshot,_=c.engine._snapshot(db.cursor(),'clinic',base.CONTACT)
            base.insert(db,'nexus_family_cancel_confirmations',dict(clinic_id='clinic',contact_digest=base.CONTACT,challenge='b'*32,snapshot_json=snapshot,requested_event='a'*64,expires_at=c.expiry,confirmation_event='a'*64,confirmation_digest='c'*64,operation_id='d'*64))
        applied=acl.apply_acl();self.assertEqual(applied.returncode,0,applied.stderr)
        policies=row_snapshot("SELECT policyname,roles,cmd,qual,with_check FROM pg_policies WHERE tablename='nexus_family_cancel_confirmations' ORDER BY policyname")
        old=row_snapshot('SELECT * FROM nexus_family_cancel_confirmations')
        constraints=row_snapshot("SELECT conname,contype,condeferrable,condeferred FROM pg_constraint WHERE conrelid='nexus_family_cancel_confirmations'::regclass AND contype IN ('f','u') ORDER BY conname")
        migrate(False);self.assertEqual(row_snapshot('SELECT * FROM nexus_family_cancel_confirmations'),old)
        self.assertEqual(row_snapshot("SELECT count(*) FROM information_schema.columns WHERE table_name='nexus_family_cancel_confirmations' AND column_name='booking_revision'"),[(0,)])
        migrate(True)
        after=row_snapshot('SELECT * FROM nexus_family_cancel_confirmations')
        self.assertEqual(after[0][:-1],old[0]);self.assertEqual(after[0][-1],0)
        self.assertEqual(row_snapshot("SELECT policyname,roles,cmd,qual,with_check FROM pg_policies WHERE tablename='nexus_family_cancel_confirmations' ORDER BY policyname"),policies)
        self.assertEqual(row_snapshot("SELECT conname,contype,condeferrable,condeferred FROM pg_constraint WHERE conrelid='nexus_family_cancel_confirmations'::regclass AND contype IN ('f','u') ORDER BY conname"),constraints)
        with self.assertRaises(psycopg.errors.InvalidColumnReference) as caught:
            with conn() as db:db.execute("INSERT INTO nexus_family_cancel_confirmations(clinic_id,contact_digest,challenge,snapshot_json,requested_event,expires_at) SELECT clinic_id,contact_digest,challenge,snapshot_json,requested_event,expires_at FROM nexus_family_cancel_confirmations ON CONFLICT(clinic_id,contact_digest) DO NOTHING")
        self.assertEqual(caught.exception.sqlstate,'42P10')
        with self.assertRaises(psycopg.errors.RaiseException):
            with conn() as db:db.execute('UPDATE nexus_family_cancel_confirmations SET booking_revision=1')
        self.assertEqual(row_snapshot('SELECT * FROM nexus_family_cancel_confirmations'),after)
    def test_02_runtime_insert_revision_only_and_crossclinic_denial(self):
        migrate(True);case=Case().moved() # rev0 confirmed; no rev1 yet
        applied=acl.apply_acl();self.assertEqual(applied.returncode,0,applied.stderr)
        with conn() as db:snapshot,_=case.engine._snapshot(db.cursor(),'clinic',base.CONTACT)
        def insert_as_runtime(clinic='clinic'):
            with runtime() as db:base.insert(db,'nexus_family_cancel_confirmations',dict(clinic_id=clinic,contact_digest=base.CONTACT,booking_revision=1,challenge='e'*32,snapshot_json=snapshot,requested_event='a'*64,expires_at=case.expiry))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):insert_as_runtime()
        with owner() as db:db.execute('GRANT INSERT(booking_revision) ON nexus_family_cancel_confirmations TO nexus_pilot_runtime_v1')
        insert_as_runtime()
        self.assertEqual(row_snapshot('SELECT booking_revision FROM nexus_family_cancel_confirmations ORDER BY booking_revision'),[(0,),(1,)])
        with runtime() as db:
            self.assertEqual(db.execute("SELECT has_column_privilege(current_user,'nexus_family_cancel_confirmations','booking_revision','INSERT'),has_column_privilege(current_user,'nexus_family_cancel_confirmations','booking_revision','UPDATE'),has_table_privilege(current_user,'nexus_family_cancel_confirmations','UPDATE')").fetchone(),(True,False,False))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with runtime() as db:db.execute('UPDATE nexus_family_cancel_confirmations SET booking_revision=1 WHERE booking_revision=0')
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):insert_as_runtime('foreign-clinic')
        self.unchanged(case)
    def test_03_real_patch_then_second_delete_receipts_projection_and_old_button(self):
        c=self.ready()
        old=c.ingest(c.first_button,'wamid.stale-original-button',True)
        self.assertNotIn('_private_cancel',old);self.assertEqual(c.http,[])
        self.assertEqual(c.run_current().state,'applied');self.applied(c)
        self.assertEqual(c.http,['GET','DELETE']);self.assertEqual(c.recover_current().state,'applied')
        self.assertEqual(c.run_current().state,'reconciliation_required');self.assertEqual(c.http,['GET','DELETE'])
    def test_04_two_sessions_real_claim_cas_one_delete(self):
        c=self.ready();claimed=threading.Event();release=threading.Event()
        pids={};results={};lock=threading.Lock();holder=[]
        original=worker.stage_cancel_rescheduled_claim_v3_in_transaction
        def tracked_connect():
            db=psycopg.connect(base.DSN,options='-c statement_timeout=15000 -c lock_timeout=12000')
            with lock:pids.setdefault(threading.current_thread().name,[]).append(db.info.backend_pid)
            return db
        c.engine.provider.connect=tracked_connect
        def track(cur,**kw):
            result=original(cur,**kw) # Real CAS executed, transaction still open.
            if threading.current_thread().name=='claim-winner':
                holder.append(cur.connection.info.backend_pid);claimed.set()
                if not release.wait(10):raise AssertionError('Claim lock was not released by observer')
            return result
        def attempt():
            try:result=c.run_current().state
            except Exception as exc:result=type(exc).__name__
            with lock:results[threading.current_thread().name]=result
        first=threading.Thread(target=attempt,name='claim-winner')
        second=threading.Thread(target=attempt,name='claim-rival')
        blocked=False
        with patch.object(worker,'stage_cancel_rescheduled_claim_v3_in_transaction',track):
            first.start()
            try:
                self.assertTrue(claimed.wait(5));second.start()
                deadline=time.monotonic()+5
                while time.monotonic()<deadline:
                    with lock:rivals=list(pids.get('claim-rival',()))
                    with conn() as db:
                        blocked=any(holder[0] in db.execute('SELECT pg_blocking_pids(%s)',(pid,)).fetchone()[0] for pid in rivals)
                    if blocked:break
                    time.sleep(.02)
                self.assertTrue(blocked,'Actual PostgreSQL lock interleaving was not observed')
                self.assertEqual(c.http,[]) # Winner claim not committed: no HTTP.
            finally:
                release.set();first.join(20)
                if second.ident is not None:second.join(20)
        self.assertFalse(first.is_alive());self.assertFalse(second.is_alive())
        self.assertEqual(results,{'claim-winner':'applied','claim-rival':'reconciliation_required'})
        self.assertTrue(set(pids['claim-winner']).isdisjoint(pids['claim-rival']))
        self.assertEqual(c.http.count('DELETE'),1);self.applied(c)
    def test_05_unknown_and_late_rollback_preserve_destination_no_replay(self):
        for fault in ('unknown','rollback'):
            with self.subTest(fault=fault):
                if fault=='rollback':reset()
                c=self.ready();c.delete_timeout=fault=='unknown'
                real=FamilyCancelNoticePG.__call__
                def notice(adapter,cur,cmd):
                    result=real(adapter,cur,cmd)
                    if fault=='rollback':raise RuntimeError('synthetic late outbox rollback')
                    return result
                with patch.object(FamilyCancelNoticePG,'__call__',notice):self.assertEqual(c.run_current().state,'reconciliation_required')
                self.assertEqual(row_snapshot('SELECT active,pending,revision FROM morpheus_changes_v1.bookings'),[(True,c.op,1)])
                self.assertEqual(len(c.holds()),1);self.assertEqual(row_snapshot('SELECT count(*) FROM morpheus_changes_v1.applied_events'),[(1,)])
                self.unchanged(c);sent=list(c.http);self.assertEqual(sent.count('DELETE'),1)
                self.assertEqual(c.run_current().state,'reconciliation_required');self.assertEqual(c.http,sent)
    def test_06_final_commit_ack_lost_recovers_without_second_delete(self):
        c=self.ready();lost=[False]
        @contextmanager
        def uncertain():
            with base.connect() as db:
                yield db
                final=db.execute('SELECT active,revision FROM morpheus_changes_v1.bookings').fetchone()==(False,2)
            if final and not lost[0]:lost[0]=True;raise OSError('synthetic final commit ACK lost')
        c.engine.provider.connect=uncertain
        self.assertEqual(c.run_current().state,'reconciliation_required');self.assertTrue(lost[0]);self.applied(c)
        c.engine.provider.connect=base.connect
        queries=['SELECT * FROM '+table+' ORDER BY 1,2' for table in ('morpheus_changes_v1.bookings','morpheus_changes_v1.operations','morpheus_changes_v1.applied_events','nexus_family_cancel_confirmations','nexus_family_pilot_events')]
        before=[row_snapshot(q) for q in queries]
        self.assertEqual(c.recover_current().state,'applied')
        self.assertEqual([row_snapshot(q) for q in queries],before);self.unchanged(c)
        self.assertEqual(c.run_current().state,'reconciliation_required');self.assertEqual(c.http,['GET','DELETE'])

if __name__=='__main__':
    acknowledge();verify_sources()
    with conn() as c:print('Disposable identity:',validate(c),flush=True)
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(ReceiptChangeV2PG)
    if suite.countTestCases()!=6:raise SystemExit('Expected exactly six delta cases')
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
