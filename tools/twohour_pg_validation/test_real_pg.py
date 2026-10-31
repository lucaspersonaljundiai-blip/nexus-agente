"""27 destructive fixture tests for an isolated local PostgreSQL 16.15 service.
Never use against production. No provider calls; approval verifiers and lost-ACK
faults are simulated, while SQL, transactions and concurrency are real.
"""
import os,sys,unittest,threading,time
from pathlib import Path
from datetime import datetime,timedelta,timezone
import psycopg
ROOT=Path(__file__).resolve().parents[2]/'nexus_integrado'
sys.path.insert(0,str(ROOT))
from nexus_adaptacao import family_pilot_window as w
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence,FenceUnavailable
# Deliberately no DATABASE_URL / arbitrary target override. Fake isolated service only.
DSN='host=127.0.0.1 hostaddr=127.0.0.1 port=55449 dbname=nexus_test user=agent password=fixture-local-only connect_timeout=5 sslmode=disable options='

def conn():return psycopg.connect(DSN)
def sql(q,p=None):
    with conn() as c:return c.execute(q,p).fetchall() if q.lstrip().upper().startswith('SELECT') else c.execute(q,p).rowcount
BASE='''CREATE TABLE nexus_family_pilot_window(clinic_id TEXT PRIMARY KEY,opens_at timestamptz NOT NULL,closes_at timestamptz NOT NULL,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),CONSTRAINT five_minutes_only CHECK(closes_at=opens_at+interval '5 minutes'));'''
def migrate(c):
    for f in ('family_pilot_window_twohour_REVIEW_ONLY.sql','pilot_refresh_fence_REVIEW_ONLY.sql'):
        c.execute((ROOT/'sql'/f).read_text().replace('ROLLBACK;','COMMIT;'))
class RealPG(unittest.TestCase):
    def setUp(self):
        with conn() as c:
            c.execute('DROP SCHEMA IF EXISTS nexus_pilot_refresh_v1 CASCADE; DROP SCHEMA public CASCADE; CREATE SCHEMA public;'+BASE)
            c.commit();migrate(c)
        self.now=sql('SELECT clock_timestamp()')[0][0];self.old=(self.now-timedelta(minutes=10),self.now-timedelta(minutes=5))
        sql('INSERT INTO nexus_family_pilot_window(clinic_id,opens_at,closes_at) VALUES(%s,%s,%s)',('clinic',*self.old))
        self.args=dict(run_id='run-fixture-00001',expected_opens_at=self.old[0],expected_closes_at=self.old[1],expected_run_id=None,starts_at=self.now+timedelta(minutes=5),actor_id='fake-owner',approval_id='fake-approval',reason='local fake fixture',approval_expires_at=self.now+timedelta(minutes=10))
    def replace(self,**changes):
        with conn() as c:return w.replace_closed_window(c.cursor(),'clinic',**(self.args|changes))
    def fence(self,connect=conn,mode='maintenance'):
        return PostgresPilotRefreshFence(connect=connect,group_id=b'x'*32,clinic_id='clinic',run_id='run-fixture-00001',principal='agent',mode=mode,enabled=True)
    def fixture(self):
        # Fictitious authorization/setup only, never provider or production credentials.
        with conn() as c:
            c.execute('INSERT INTO nexus_family_pilot_window_history VALUES(%s,%s,%s,%s,7200,%s,NULL,%s,%s,%s,%s)',('run-fixture-00001','clinic',self.now-timedelta(seconds=10),self.now+timedelta(seconds=7190),self.now,'fake','fake','fake',self.now))
            c.execute('UPDATE nexus_family_pilot_window SET opens_at=%s,closes_at=%s,duration_seconds=7200,active_run_id=%s',(self.now-timedelta(seconds=10),self.now+timedelta(seconds=7190),'run-fixture-00001'))
            c.execute("INSERT INTO nexus_pilot_refresh_v1.fences(group_id,clinic_id,run_id,generation,state,authority_until,read_refresh_authorized,write_refresh_authorized,refresh_ready_until) VALUES(%s,'clinic','run-fixture-00001',1,'RUNNING',%s,TRUE,TRUE,%s)",(b'x'*32,self.now+timedelta(seconds=7190),self.now+timedelta(seconds=30)))
        return self.fence()
    def test_migration_preserves_legacy(self):
        self.assertEqual(sql('SELECT opens_at,closes_at,duration_seconds,active_run_id FROM nexus_family_pilot_window')[0],(*self.old,300,None))
    def test_review_ddl_default_rollback(self):
        with conn() as c:
            c.execute('DROP SCHEMA nexus_pilot_refresh_v1 CASCADE;DROP SCHEMA public CASCADE;CREATE SCHEMA public;'+BASE);c.commit()
            c.execute((ROOT/'sql/family_pilot_window_twohour_REVIEW_ONLY.sql').read_text())
            self.assertIsNone(c.execute("SELECT to_regclass('nexus_family_pilot_window_history')").fetchone()[0])
    def test_archival_and_duration(self):
        r=self.replace();self.assertEqual(sql('SELECT opens_at,closes_at,duration_seconds FROM nexus_family_pilot_window_history WHERE run_id=%s',(r['previous_run_id'],))[0],(*self.old,300))
        self.assertEqual(sql('SELECT closes_at-opens_at FROM nexus_family_pilot_window')[0][0],timedelta(hours=2))
    def test_immutable_update(self):
        self.replace()
        with self.assertRaises(psycopg.Error):sql("UPDATE nexus_family_pilot_window_history SET reason='changed'")
    def test_immutable_delete(self):
        self.replace()
        with self.assertRaises(psycopg.Error):sql('DELETE FROM nexus_family_pilot_window_history')
    def test_immutable_truncate(self):
        self.replace()
        with self.assertRaises(psycopg.Error):sql('TRUNCATE nexus_family_pilot_window_history CASCADE')
    def test_repeat_does_not_extend(self):
        self.replace();before=sql('SELECT * FROM nexus_family_pilot_window')
        with self.assertRaises(PermissionError):self.replace()
        self.assertEqual(before,sql('SELECT * FROM nexus_family_pilot_window'))
        self.assertEqual(2,sql('SELECT count(*) FROM nexus_family_pilot_window_history')[0][0])
    def test_concurrent_cas_one_winner(self):
        barrier=threading.Barrier(2);results=[]
        def run(i):
            barrier.wait()
            try:self.replace(run_id=f'run-fixture-0000{i}');results.append('ok')
            except PermissionError:results.append('stale')
        ts=[threading.Thread(target=run,args=(i,)) for i in (2,3)]
        for t in ts:t.start()
        for t in ts:t.join(8)
        self.assertEqual(sorted(results),['ok','stale']);self.assertEqual(2,sql('SELECT count(*) FROM nexus_family_pilot_window_history')[0][0])
    def test_share_lock_blocks_replacement(self):
        c=conn();c.execute("SELECT * FROM nexus_family_pilot_window WHERE clinic_id='clinic' FOR SHARE")
        done=threading.Event();errors=[]
        def run():
            try:self.replace()
            except Exception as e:errors.append(type(e).__name__)
            finally:done.set()
        t=threading.Thread(target=run);t.start();self.assertFalse(done.wait(.25));c.rollback();c.close();t.join(5);self.assertTrue(done.is_set());self.assertEqual(errors,[])
    def test_rollback_removes_archive_and_projection(self):
        c=conn();w.replace_closed_window(c.cursor(),'clinic',**self.args);c.rollback();c.close()
        self.assertEqual(0,sql('SELECT count(*) FROM nexus_family_pilot_window_history')[0][0]);self.assertEqual(self.old,sql('SELECT opens_at,closes_at FROM nexus_family_pilot_window')[0])
    def test_gate_success_releases_lease(self):
        f=self.fixture()
        with f.operation(kind='request') as generation:self.assertEqual(generation,1);self.assertEqual(f.snapshot()['inflight'],1)
        self.assertEqual(f.snapshot()['inflight'],0)
    def test_exception_retains_lease_and_blocks_drain(self):
        f=self.fixture()
        with self.assertRaises(RuntimeError):
            with f.operation(kind='worker'):raise RuntimeError('fake provider unknown')
        self.assertEqual(f.snapshot()['inflight'],1);f.pause('a'*64)
        with self.assertRaises(FenceUnavailable):f.acknowledge_drained('a'*64)
    def test_drain_refresh_resume_requires_new_readiness(self):
        f=self.fixture();f.pause('a'*64)
        with self.assertRaises(FenceUnavailable):
            with f.operation(kind='request'):self.fail('entered')
        f.acknowledge_drained('a'*64);f.claim_refresh('a'*64,1);self.assertEqual(f.resume('a'*64,1,lambda c:True),2)
        with self.assertRaises(FenceUnavailable):
            with f.operation(kind='request'):self.fail('entered')
        f.attest_ready('b'*64,lambda c:True)
        with self.assertRaises(FenceUnavailable):
            with f.operation(kind='request',expected_generation=1):self.fail('stale generation entered')
        with f.operation(kind='request',expected_generation=2):pass
    def test_unknown_never_auto_releases(self):
        f=self.fixture();f.pause('a'*64);f.mark_unknown('a'*64)
        with self.assertRaises(FenceUnavailable):
            with f.operation(kind='worker'):self.fail('entered')
        self.assertEqual(f.snapshot()['state'],'UNKNOWN')
    def test_stale_generation_rejected(self):
        f=self.fixture()
        with self.assertRaises(FenceUnavailable):
            with f.operation(kind='request',expected_generation=2):self.fail('entered')
        self.assertEqual(f.snapshot()['inflight'],0)
    def test_expired_readiness_rejected(self):
        f=self.fixture();sql("UPDATE nexus_pilot_refresh_v1.fences SET refresh_ready_until=clock_timestamp()-interval '1 second'")
        with self.assertRaises(FenceUnavailable):
            with f.operation(kind='request'):self.fail('entered')
    def test_gate_lock_timeout(self):
        f=self.fixture();c=conn();c.execute('SELECT * FROM nexus_pilot_refresh_v1.fences FOR UPDATE')
        start=time.monotonic()
        try:
            with self.assertRaises(FenceUnavailable):f.snapshot()
            self.assertGreater(time.monotonic()-start,1.8);self.assertLess(time.monotonic()-start,4)
        finally:c.rollback();c.close()
    def test_insert_commit_uncertain_retains_lease_no_body(self):
        self.fixture()
        class Uncertain:
            def __init__(self):self.c=conn()
            autocommit=False
            def cursor(self):return self.c.cursor()
            def commit(self):self.c.commit();raise OSError('simulated lost commit acknowledgement')
            def rollback(self):self.c.rollback()
            def close(self):self.c.close()
        f=self.fence(connect=Uncertain)
        with self.assertRaises(FenceUnavailable):
            with f.operation(kind='worker'):self.fail('body must not run')
        self.assertEqual(sql('SELECT count(*) FROM nexus_pilot_refresh_v1.operations')[0][0],1)
    def test_failed_private_verification_rolls_back(self):
        f=self.fixture();f.pause('a'*64);f.acknowledge_drained('a'*64);f.claim_refresh('a'*64,1)
        with self.assertRaises(FenceUnavailable):f.resume('a'*64,1,lambda c:False)
        self.assertEqual(f.snapshot()['state'],'REFRESHING');self.assertEqual(f.snapshot()['generation'],1)
    def test_wrong_principal_fails_closed(self):
        self.fixture();f=PostgresPilotRefreshFence(connect=conn,group_id=b'x'*32,clinic_id='clinic',run_id='run-fixture-00001',principal='not-agent',enabled=True)
        with self.assertRaises(FenceUnavailable):f.snapshot()
    def test_runtime_column_acl_and_private_approval_separation(self):
        self.fixture()
        with conn() as c:
            c.execute("DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='fixture_runtime') THEN CREATE ROLE fixture_runtime LOGIN PASSWORD 'fixture-local-only'; END IF; END $$")
            c.execute("GRANT USAGE ON SCHEMA public,nexus_pilot_refresh_v1 TO fixture_runtime; GRANT SELECT ON nexus_family_pilot_window,nexus_pilot_refresh_v1.fences,nexus_pilot_refresh_v1.operations TO fixture_runtime; GRANT UPDATE(lock_anchor) ON nexus_pilot_refresh_v1.fences TO fixture_runtime; GRANT INSERT,DELETE ON nexus_pilot_refresh_v1.operations TO fixture_runtime")
            c.commit()
            c.execute((ROOT.parent/'private_maintenance/private_approvals_REVIEW_ONLY.sql').read_text().replace('ROLLBACK;','COMMIT;'))
        def runtime():return psycopg.connect(DSN.replace('user=agent','user=fixture_runtime'))
        f=PostgresPilotRefreshFence(connect=runtime,group_id=b'x'*32,clinic_id='clinic',run_id='run-fixture-00001',principal='fixture_runtime',enabled=True)
        with f.operation(kind='request'):pass
        with runtime() as c:c.execute('UPDATE nexus_pilot_refresh_v1.fences SET lock_anchor=TRUE')
        for q in ("UPDATE nexus_pilot_refresh_v1.fences SET state='CLOSED'",'UPDATE nexus_pilot_refresh_v1.fences SET read_refresh_authorized=FALSE','UPDATE nexus_pilot_refresh_v1.fences SET refresh_ready_until=NULL','SELECT * FROM nexus_pilot_refresh_v1.private_approvals'):
            with self.subTest(sql=q),self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with runtime() as c:c.execute(q)
    def test_live_lease_drain_waits_then_succeeds(self):
        f=self.fixture();entered=threading.Event();release=threading.Event();errors=[]
        def run():
            try:
                with self.fence().operation(kind='worker'):entered.set();release.wait(5)
            except Exception as e:errors.append(type(e).__name__)
        t=threading.Thread(target=run);t.start();self.assertTrue(entered.wait(3));f.pause('a'*64)
        with self.assertRaises(FenceUnavailable):f.acknowledge_drained('a'*64)
        release.set();t.join(5);self.assertEqual(errors,[]);self.assertEqual(f.acknowledge_drained('a'*64)['state'],'DRAINED')
    def test_pause_commit_uncertain_stays_fenced(self):
        self.fixture()
        class Uncertain:
            def __init__(self):self.c=conn()
            autocommit=False
            def cursor(self):return self.c.cursor()
            def commit(self):self.c.commit();raise OSError('simulated lost ack')
            def rollback(self):self.c.rollback()
            def close(self):self.c.close()
        with self.assertRaises(FenceUnavailable):self.fence(connect=Uncertain).pause('a'*64)
        self.assertEqual(self.fence().snapshot()['state'],'DRAINING')
        with self.assertRaises(FenceUnavailable):
            with self.fence().operation(kind='request'):self.fail('entered')
    def test_invalid_duration_rejected_by_database(self):
        with self.assertRaises(psycopg.errors.CheckViolation):sql("UPDATE nexus_family_pilot_window SET duration_seconds=10800,closes_at=opens_at+interval '3 hours'")
    def test_active_run_cross_clinic_fk_rejected(self):
        self.replace()
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):sql("INSERT INTO nexus_family_pilot_window(clinic_id,opens_at,closes_at,duration_seconds,active_run_id) SELECT 'other',opens_at,closes_at,duration_seconds,active_run_id FROM nexus_family_pilot_window")
    def test_lock_anchor_false_rejected_by_database(self):
        self.fixture()
        with self.assertRaises(psycopg.errors.CheckViolation):sql('UPDATE nexus_pilot_refresh_v1.fences SET lock_anchor=FALSE')
    def test_read_committed_required(self):
        self.fixture()
        def bad():
            c=conn();c.isolation_level=psycopg.IsolationLevel.SERIALIZABLE;return c
        with self.assertRaises(FenceUnavailable):self.fence(connect=bad).snapshot()
if __name__=='__main__':
    # Fail before destructive fixture setup unless the exact disposable service is selected.
    if os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG') != 'fictitious-local-service-only':
        raise SystemExit('Explicit disposable-service acknowledgment required')
    with conn() as c:
        proof=c.execute("SELECT current_database(),current_user,session_user,current_setting('server_version_num')::int").fetchone()
        if proof != ('nexus_test','agent','agent',160015):
            raise SystemExit(f'Unexpected disposable PostgreSQL identity/version: {proof!r}')
        print(f'Disposable PostgreSQL proof: {proof!r}',flush=True)
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(RealPG)
    if suite.countTestCases()!=27:raise SystemExit('Expected exactly 27 PostgreSQL cases')
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)



