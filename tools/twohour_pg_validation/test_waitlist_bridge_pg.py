"""Six future isolated PostgreSQL cases, not a provider/CREATE E2E test."""
import hashlib,json,os,sys,threading,time,unittest
from pathlib import Path
from datetime import datetime,timedelta
from contextlib import ExitStack
from unittest.mock import patch
import psycopg
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'nexus_integrado'))
import test_waitlist_ledger_pg as ledger
from test_activation_acl_pg import acknowledge,validate,owner,runtime,ROLE,OWNER
import test_activation_acl_pg as acl
import waitlist_bridge_fixture as fixture
from nexus_adaptacao.family_waitlist_handoff_pg import code
from nexus_adaptacao.family_calendar_provider_pg import OfferRefreshRequired

H='nexus_family_waitlist_handoffs';D='nexus_family_waitlist_confirmation_dispatch'
TABLES=(H,D)
def rows(q,p=()):
    with owner() as c:return c.execute(q,p).fetchall()
def verify_sources():
    data=json.loads((HERE/'waitlist_bridge_manifest.json').read_text())
    for name,digest in data['required_sha256'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:raise PermissionError('Pinned source changed: '+name)
def reset():
    acknowledge();verify_sources();acl.reset() # schema fixture only, no prior suite
    with owner() as c:
        validate(c,OWNER);c.commit();c.autocommit=True
        raw=(ROOT/'nexus_integrado/sql/family_cancel_after_reschedule_REVIEW_ONLY.sql').read_text()
        assert raw.rstrip().endswith('ROLLBACK;')
        index=raw.rfind('ROLLBACK;');c.execute(raw[:index]+'COMMIT;'+raw[index+9:])
    fixture.install_preparation()
def state():return tuple(rows('SELECT * FROM '+t+' ORDER BY 1,2') for t in TABLES)

class WaitlistBridgePG(unittest.TestCase):
    def setUp(self):reset()
    def ready(self,*,grants=True,installed=False,window_remaining=None):
        if not installed:fixture.install(commit=True)
        f=fixture.Fixture(window_remaining=window_remaining)
        if grants:fixture.grants()
        stack=ExitStack();self.addCleanup(stack.close);stack.enter_context(f.io())
        return f
    def test_01_default_rollback_fk_uniqueness_immutable_history(self):
        audit=ROOT/'nexus_integrado/sql/family_waitlist_audit_outcome_REVIEW_ONLY.sql'
        definition="SELECT pg_get_constraintdef(oid,false) FROM pg_constraint WHERE conrelid='nexus_family_pilot_audit'::regclass AND conname='nexus_family_pilot_audit_outcome_check'"
        with owner() as c:c.execute("INSERT INTO nexus_family_pilot_audit(clinic_id,event_digest,role,event_kind,outcome) VALUES(%s,%s,'MAE','patient','prompt')",(fixture.CLINIC,'b'*64))
        previous=rows(definition);history=rows('SELECT * FROM nexus_family_pilot_audit')
        self.assertNotIn('waitlist_interest',previous[0][0])
        fixture.review_sql(audit,False)
        self.assertEqual(rows(definition),previous);self.assertEqual(rows('SELECT * FROM nexus_family_pilot_audit'),history)
        with self.assertRaises(psycopg.errors.CheckViolation):
            with owner() as c:c.execute("INSERT INTO nexus_family_pilot_audit(clinic_id,event_digest,role,event_kind,outcome) VALUES(%s,%s,'MAE','patient','waitlist_interest')",(fixture.CLINIC,'c'*64))
        fixture.review_sql(audit,True) # actual preimage/deparser guard must pass
        self.assertIn('waitlist_interest',rows(definition)[0][0]);self.assertEqual(rows('SELECT * FROM nexus_family_pilot_audit'),history)
        postimage=rows(definition)
        with self.assertRaises(AssertionError):fixture.review_sql(audit,True) # drift/already-applied denies
        self.assertEqual(rows(definition),postimage)
        for name,table in zip(('family_waitlist_handoff_REVIEW_ONLY.sql','family_waitlist_confirmation_dispatch_REVIEW_ONLY.sql'),TABLES):
            path=ROOT/'nexus_integrado/sql'/name
            fixture.review_sql(path,False)
            self.assertEqual(rows('SELECT to_regclass(%s)',(table,)),[(None,)])
            fixture.review_sql(path,True) # dependency exists before next migration
        f=self.ready(installed=True)
        # Invalid FK is tested on a legitimate planned row, not a duplicate PK.
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            with owner() as c:
                c.execute('UPDATE '+H+" SET state='selected',selection_event=%s,selection_delivery_event=%s,selection_provider_ref=%s,selected_at=clock_timestamp(),acceptance_payload=%s WHERE clinic_id=%s",('e'*64,'e'*64,'e'*64,'{}',fixture.CLINIC))
        with self.assertRaises(psycopg.errors.CheckViolation):
            with owner() as c:
                c.execute('UPDATE '+H+" SET state='selected',selection_event=%s,selection_delivery_event=%s,selection_provider_ref=%s,selected_at=expires_at,acceptance_payload='{}' WHERE clinic_id=%s",(f.first_event,f.first_event,f.first_ref,fixture.CLINIC))
        with f.admission():turn=f.select()
        before=state()
        for table in TABLES:
            for q in ('DELETE FROM '+table,'TRUNCATE '+table+' CASCADE','UPDATE '+table+" SET run_id='foreign'"):
                with self.subTest(q=q),self.assertRaises(psycopg.errors.RaiseException):
                    with owner() as c:c.execute(q)
        with self.assertRaises(psycopg.errors.UniqueViolation):
            with owner() as c:c.execute('INSERT INTO '+D+' SELECT * FROM '+D)
        columns=fixture.INSERT_COLUMNS[D].split(',')
        forged=list(rows('SELECT '+','.join(columns)+' FROM '+D)[0]);forged[columns.index('contact_digest')]='e'*64
        with self.assertRaises(psycopg.errors.RaiseException):
            with owner() as c:c.execute('INSERT INTO '+D+'('+','.join(columns)+') VALUES('+','.join(['%s']*len(forged))+')',forged)
        self.assertEqual(state(),before)
        self.assertEqual(rows('SELECT selection_event FROM '+D),[(turn['event_digest'],)])
    def test_02_real_runtime_narrow_acl_rls_no_receipt_update(self):
        f=self.ready(grants=False)
        for table in TABLES:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with runtime() as c:c.execute('SELECT * FROM '+table)
        fixture.grants()
        with owner() as c:
            for table in TABLES:
                enabled=c.execute('SELECT relrowsecurity FROM pg_class WHERE oid=%s::regclass',(table,)).fetchone()[0]
                self.assertTrue(enabled)
                policy=c.execute('SELECT roles,qual,with_check FROM pg_policies WHERE tablename=%s',(table,)).fetchall()
                self.assertEqual(len(policy),1)
                self.assertEqual(policy[0][0],[ROLE])
                for predicate in policy[0][1:]:
                    self.assertIn(fixture.CLINIC,predicate);self.assertIn(fixture.RUN,predicate)
        with runtime() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM '+H).fetchone(),(1,))
            for table in TABLES:
                self.assertEqual(c.execute("SELECT has_table_privilege(current_user,%s,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER'),has_any_column_privilege(current_user,%s,'INSERT WITH GRANT OPTION,UPDATE WITH GRANT OPTION')",(table,table)).fetchone(),(False,False))
            self.assertFalse(c.execute("SELECT has_column_privilege(current_user,'nexus_family_pilot_events','reply_payload','UPDATE')").fetchone()[0])
            self.assertFalse(c.execute("SELECT has_any_column_privilege(current_user,'nexus_family_reply_receipts','UPDATE')").fetchone()[0])
        for table in TABLES:
            for q in ('DELETE FROM '+table,'TRUNCATE '+table,'UPDATE '+table+" SET run_id='foreign'"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    with runtime() as c:c.execute(q)
        # Out-of-scope targets fail in the exact-parent trigger before WITH CHECK;
        # inspect both actual RLS policies as well, without claiming a policy-only SQLSTATE.
        cols='clinic_id,run_id,operation_id,contact_digest,offer_id,offer_json,session_sha,selection_payload,expires_at'
        source=list(rows('SELECT '+cols+' FROM '+H)[0])
        for index in (0,1):
            values=source.copy();values[index]='foreign'
            with self.assertRaises(psycopg.errors.RaiseException):
                with runtime() as c:c.execute('INSERT INTO '+H+'('+cols+') VALUES('+','.join(['%s']*len(values))+')',values)
        with f.admission():
            turn=f.select();result=f.send(turn)
        self.assertTrue(result['meta_accepted']);self.assertEqual(f.http_calls,1)
    def test_03_real_ingest_sender_signed_status_and_causal_accept(self):
        f=self.ready()
        with f.admission():
            turn=f.select();event=turn['event_digest']
            self.assertEqual(rows('SELECT selection_event FROM '+D),[(event,)])
            self.assertEqual(rows('SELECT delivery_state FROM nexus_family_pilot_events WHERE event_digest=%s',(event,)),[('queued',)])
            result=f.send(turn);self.assertTrue(result['meta_accepted']);self.assertFalse(result['delivery_confirmed'])
            raw=f.raw(body=code(f.offer,'accept',fixture.KEY),identity='wamid.fixture-accept')
            with self.assertRaises(PermissionError):f.ingest(raw)
            with self.assertRaises(PermissionError):f.status('delivered',signature='sha256='+'0'*64)
            f.status('delivered')
            f.refresh() # strict acceptance READ begins after selected_at
            accepted=f.ingest(raw)
        self.assertEqual(rows('SELECT state FROM '+H),[('accepted',)])
        self.assertIsNone(accepted['reply']);self.assertEqual(f.http_calls,1)
        with f.admission():
            duplicate=f.ingest(raw);self.assertFalse(duplicate['new'])
            with self.assertRaises(PermissionError):f.ingest(f.raw(body=code(f.offer,'accept',fixture.KEY),identity='wamid.fixture-accept-again'))
        self.assertEqual(f.http_calls,1)
    def test_04_bad_sources_read_consent_and_preview_rollback(self):
        f=self.ready();before=state()
        with f.admission():
            now=rows('SELECT clock_timestamp()')[0][0]
            for timestamp in (None,'bad',str(int(now.timestamp())-301),str(int(now.timestamp())+100)):
                with self.subTest(timestamp=timestamp),self.assertRaises(PermissionError):f.ingest(f.raw(timestamp=timestamp))
            f.ledger.started=datetime.fromisoformat(f.offer['created'])-timedelta(seconds=1)
            with self.assertRaises(OfferRefreshRequired):f.ingest(f.raw())
            f.refresh()
            original=f.bridge.record
            def fail_after_insert(*args,**kwargs):original(*args,**kwargs);raise ValueError('synthetic late dispatch failure')
            with patch.object(f.bridge,'record',side_effect=fail_after_insert),self.assertRaises(ValueError):f.select()
            self.assertEqual(state(),before)
            with owner() as c:c.execute('UPDATE nexus_pilot_refresh_v1.fences SET refresh_ready_until=clock_timestamp() WHERE group_id=%s',(fixture.GROUP,))
            with self.assertRaises(PermissionError):f.select()
            with owner() as c:c.execute("UPDATE nexus_pilot_refresh_v1.fences SET refresh_ready_until=least(authority_until,clock_timestamp()+interval '5 minutes') WHERE group_id=%s",(fixture.GROUP,))
            with owner() as c:c.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=false WHERE clinic_id=%s AND contact_digest=%s',(fixture.CLINIC,f.contact))
            with self.assertRaises(PermissionError):f.select()
        self.assertEqual(state(),before);self.assertEqual(f.http_calls,0)
        with owner() as c:c.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=true WHERE clinic_id=%s AND contact_digest=%s',(fixture.CLINIC,f.contact))
        # PARAR follows its actual no-occupancy ingress branch; no fake READ.
        raw=json.loads(f.raw(identity='wamid.fixture-stop'))
        message=raw['entry'][0]['changes'][0]['value']['messages'][0]
        message.pop('interactive');message.update(type='text',text={'body':'PARAR'})
        with f.admission():f.ingest(json.dumps(raw).encode())
        self.assertEqual(rows('SELECT state FROM '+H),[('invalidated',)])
        self.assertEqual(rows('SELECT count(*) FROM '+D),[(0,)])
    def test_05_two_connections_observed_blocking_one_dispatch_send(self):
        f=self.ready();held=threading.Event();release=threading.Event();holder=[];results=[];errors=[]
        original=f.bridge.record
        def pause(cur,**kw):
            original(cur,**kw);holder.append(cur.connection.info.backend_pid);held.set()
            if not release.wait(10):raise AssertionError('Observer did not release actual row locks')
        def work():
            try:
                with f.admission():
                    turn=f.select();results.append(turn)
                    if turn['new']:f.send(turn)
            except Exception as exc:errors.append(exc)
        with patch.object(f.bridge,'record',side_effect=pause):
            a=threading.Thread(target=work,name='selection-first');b=threading.Thread(target=work,name='selection-rival')
            a.start()
            try:
                self.assertTrue(held.wait(10));b.start();deadline=time.monotonic()+8;blocked=[]
                while time.monotonic()<deadline:
                    blocked=rows('SELECT pid FROM pg_stat_activity WHERE datname=current_database() AND %s=ANY(pg_blocking_pids(pid))',(holder[0],))
                    if blocked:break
                    time.sleep(.025)
                self.assertTrue(blocked,'No real PostgreSQL overlapping lock observed')
            finally:
                release.set();a.join(15)
                if b.ident is not None:b.join(15)
        self.assertFalse(a.is_alive());self.assertFalse(b.is_alive());self.assertEqual(errors,[])
        self.assertEqual(sum(t['new'] for t in results),1);self.assertEqual(rows('SELECT count(*) FROM '+D),[(1,)])
        self.assertEqual(f.http_calls,1)
    def test_06_commit_ack_loss_http_unknown_no_replay(self):
        f=self.ready()
        with f.admission():
            f.fail_ack=True
            with self.assertRaises(OSError):f.select()
            before=state();duplicate=f.select();self.assertFalse(duplicate['new']);self.assertEqual(state(),before)
            event=rows('SELECT selection_event FROM '+H)[0][0]
            f.timeout=True;turn={'sender':fixture.SENDER,'event_digest':event}
            result=f.send(turn);self.assertFalse(result['meta_accepted'])
            with self.assertRaises(PermissionError):f.send(turn)
        self.assertEqual(f.http_calls,1)
        self.assertEqual(rows('SELECT delivery_state FROM nexus_family_pilot_events WHERE event_digest=%s',(event,)),[('unknown',)])
        self.assertEqual(state(),before)
        # Bounded second subcase: actual persisted window cap, not a fake clock.
        reset();short=self.ready(window_remaining=12)
        with short.admission():
            turn=short.select();short.send(turn);short.status('delivered')
            created=datetime.fromisoformat(short.offer['created']);expires=datetime.fromisoformat(short.offer['expires'])
            closes=rows('SELECT closes_at FROM nexus_family_pilot_window WHERE clinic_id=%s',(fixture.CLINIC,))[0][0]
            self.assertGreater(expires,created);self.assertLessEqual((expires-created).total_seconds(),12)
            self.assertLessEqual(expires,closes)
            prep_expiry=rows('SELECT expires_at FROM nexus_family_waitlist_preparations')[0][0]
            self.assertLessEqual(expires,prep_expiry)
            start=datetime.fromisoformat(short.offer['options'][0][1])
            cap=min(prep_expiry,closes,start)
            self.assertLessEqual(expires,cap);self.assertLess((cap-expires).total_seconds(),1)
            before=state();limit=time.monotonic()+14
            while rows('SELECT clock_timestamp()')[0][0]<expires:
                if time.monotonic()>=limit:raise AssertionError('Bounded expiry wait exceeded')
                time.sleep(.05)
            short.refresh()
            with self.assertRaises(PermissionError):short.ingest(short.raw(body=code(short.offer,'accept',fixture.KEY),identity='wamid.fixture-too-late'))
            self.assertEqual(state(),before);self.assertEqual(short.http_calls,1)

if __name__=='__main__':
    acknowledge();verify_sources()
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(WaitlistBridgePG)
    assert suite.countTestCases()==6
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
