"""Prepared PG16 private approval tests; existing disposable Unix lab ONLY.

No lifecycle/install/network/DSN. NO tests in this module have run here.
Role creation/DDL below are synthetic lab setup behind all inherited gates.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import os
import threading
import time
import unittest
from unittest.mock import patch
import test_google_operator_candidate_pg_real as candidate
from test_google_operator_login_pg_real import ObservedConnection,observe_deadline
from nexus_adaptacao.google_operator_candidate_approval_pg import PrivateCandidateApprovalStore,SCHEMA_SQL
from nexus_adaptacao.google_operator_login import SupervisedFirstAdmin
from nexus_adaptacao.google_operator_login_pg import SCHEMA_SQL as LOGIN_SCHEMA,OperatorStorageRejected

lab=candidate.lab
OPT_IN='local-synthetic-private-approval-only'
ENABLED=os.environ.get('NEXUS_PG_APPROVAL_TESTS')==OPT_IN
REVIEW_ROLE='nexus_candidate_review_test'

def guard():
    if os.environ.get('NEXUS_PG_APPROVAL_TESTS')!=OPT_IN:raise RuntimeError('Explicit private approval disposable lab required')
    return candidate.guard()

def connect(admin=False):
    guard();return candidate.connect(admin=admin)

def review_connect():
    guard();db=connect(admin=True)
    try:
        db.execute('SET ROLE nexus_candidate_review_test')
        if db.execute('SELECT current_user').fetchone()[0]!=REVIEW_ROLE:raise RuntimeError('Restricted reviewer role required')
        return db
    except Exception:db.close();raise

@unittest.skipUnless(ENABLED and candidate.ENABLED and lab.ENABLED and lab.pg.ENABLED,
                    'Explicit disposable approval PG lab required; NOT executed')
class RealApprovalPGTests(unittest.TestCase):
    def setUp(self):
        guard();self.role_created=False
        self.f=candidate.RealCandidatePGTests(methodName='runTest');self.addCleanup(self.f.doCleanups);self.f.setUp()
        self.addCleanup(self.cleanup)
        # Parent fixture has already checked PG16, local-only server, lab name,
        # restricted runtime flags and marker BEFORE any schema/role mutation.
        with connect(admin=True) as db:
            if db.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(REVIEW_ROLE,)).fetchone():
                raise RuntimeError('Existing reviewer role not owned by this fixture')
            db.execute('CREATE ROLE nexus_candidate_review_test NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS')
            db.execute('DROP SCHEMA IF EXISTS nexus_operator_v1 CASCADE');db.execute(LOGIN_SCHEMA);db.execute(SCHEMA_SQL)
            db.execute('GRANT USAGE ON SCHEMA nexus_identification_v1,nexus_operator_v1 TO nexus_candidate_review_test')
            db.execute('GRANT SELECT ON nexus_identification_v1.supervisors,nexus_identification_v1.challenges,nexus_identification_v1.candidates,nexus_identification_v1.candidate_approvals,nexus_operator_v1.bootstrap TO nexus_candidate_review_test')
            db.execute('GRANT UPDATE(active) ON nexus_identification_v1.supervisors TO nexus_candidate_review_test')
            db.execute('GRANT UPDATE(revoked) ON nexus_identification_v1.challenges TO nexus_candidate_review_test')
            db.execute('GRANT INSERT,UPDATE(revoked_at) ON nexus_identification_v1.candidate_approvals TO nexus_candidate_review_test')
            db.execute('GRANT INSERT,UPDATE(consumed_at) ON nexus_operator_v1.bootstrap TO nexus_candidate_review_test')
        self.role_created=True
        self.assertTrue(self.f.sink()(self.f.candidate))
        self.approval=SupervisedFirstAdmin('synthetic-approval',self.f.candidate.subject,'synthetic-operator',
            'synthetic-clinic','synthetic-calendar',self.f.candidate.expires_at)
    def cleanup(self):
        guard()
        if self.role_created:
            with connect(admin=True) as db:
                db.execute('DROP SCHEMA IF EXISTS nexus_identification_v1 CASCADE')
                db.execute('DROP SCHEMA IF EXISTS nexus_operator_v1 CASCADE')
                db.execute('DROP ROLE nexus_candidate_review_test')
    def actor(self,factory=review_connect):
        return PrivateCandidateApprovalStore(administrative_store=lab.store(factory),clock=lab.now)
    def promote(self,actor=None,approval=None):
        a=self.f.fixture.a
        return (actor or self.actor()).promote(challenge_digest=a.challenge_digest,browser_digest=a.browser_digest,
            supervisor_reference=a.reference,approval=approval or self.approval)
    def revoke(self,actor=None):return (actor or self.actor()).revoke_supervisor(supervisor_reference=self.f.fixture.a.reference)
    def load(self,actor=None,**changes):
        a=self.f.fixture.a
        args=dict(approval_id=self.approval.approval_id,challenge_digest=a.challenge_digest,
                  browser_digest=a.browser_digest,supervisor_reference=a.reference)
        return (actor or self.actor()).load_bootstrap(**(args|changes))
    def scalar(self,sql):
        with connect(admin=True) as db:return db.execute(sql).fetchone()[0]
    def counts(self):return tuple(self.scalar('SELECT count(*) FROM '+table) for table in
        ('nexus_identification_v1.candidate_approvals','nexus_operator_v1.bootstrap'))
    def test_01_schema_fk_and_separate_least_privilege(self):
        import psycopg
        self.assertTrue(self.promote());self.assertEqual((1,1),self.counts())
        self.assertEqual(self.approval,self.load(),'Restricted reviewer can read/lock existing bootstrap')
        for factory,statements in (
            (connect,['SELECT * FROM nexus_identification_v1.candidate_approvals','UPDATE nexus_identification_v1.supervisors SET active=FALSE',
                'INSERT INTO nexus_operator_v1.bootstrap(approval_hash) VALUES(NULL)']),
            (review_connect,['SELECT * FROM nexus_operator_v1.principals','UPDATE nexus_identification_v1.candidates SET expires_at=expires_at',
                'UPDATE nexus_operator_v1.bootstrap SET ciphertext=ciphertext','DELETE FROM nexus_identification_v1.candidate_approvals',
                'CREATE TABLE nexus_identification_v1.forbidden(x int)'])):
            for sql in statements:
                with factory() as db:
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):db.execute(sql)
                    db.rollback()
        with review_connect() as db:
            flags=db.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user').fetchone()
            self.assertEqual((False,)*5,flags)
        with connect(admin=True) as db:
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                db.execute('INSERT INTO nexus_identification_v1.candidate_approvals VALUES(%s,%s,%s,clock_timestamp(),NULL)',(b'z'*32,b'y'*32,b'x'*32))
            db.rollback()
    def test_02_four_promotions_have_one_winner(self):
        gate=threading.Barrier(4)
        def run(i):
            gate.wait(timeout=10)
            try:return self.promote(approval=replace(self.approval,approval_id='synthetic-'+str(i)))
            except OperatorStorageRejected:return False
        with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(run,range(4)))
        self.assertEqual(1,sum(results));self.assertEqual((1,1),self.counts())
    def wait_lock(self,pids):
        limit=time.monotonic()+2
        while time.monotonic()<limit:
            if pids:
                with connect(admin=True) as db:
                    row=db.execute('SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s',(pids[0],)).fetchone()
                if row and row[0]=='Lock':return
            time.sleep(.01)
        self.fail('Actual lock wait not observed; not a concurrency proof')
    def paused_factory(self,entered,release):
        class BeforeCommit:
            def __init__(self,db):self.db=db
            def __getattr__(self,n):return getattr(self.db,n)
            def commit(self):
                entered.set()
                if not release.wait(timeout=5):raise TimeoutError('Synthetic pause deadline')
                self.db.commit()
        return lambda:BeforeCommit(review_connect())
    def test_03_promotion_commits_while_revocation_waits_then_is_revoked(self):
        entered=threading.Event();release=threading.Event();pids=[]
        actor=self.actor(self.paused_factory(entered,release))
        def revoker_connection():
            db=review_connect();pids.append(db.info.backend_pid);return db
        with ThreadPoolExecutor(max_workers=2) as pool:
            promoted=pool.submit(self.promote,actor)
            try:
                self.assertTrue(entered.wait(timeout=3),'Promotion reached COMMIT after both INSERTs')
                revoked=pool.submit(self.revoke,self.actor(revoker_connection))
                self.wait_lock(pids)
            finally:release.set()
            self.assertTrue(promoted.result(timeout=5));self.assertTrue(revoked.result(timeout=5))
        self.assertFalse(self.scalar('SELECT active FROM nexus_identification_v1.supervisors'))
        self.assertEqual((1,1),self.counts())
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_operator_v1.bootstrap WHERE consumed_at IS NOT NULL'))
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_identification_v1.candidate_approvals WHERE revoked_at IS NOT NULL'))
        with self.assertRaises(OperatorStorageRejected):self.promote()
    def prepare_login(self):
        self.promote()
        with connect(admin=True) as db:
            db.execute('GRANT USAGE ON SCHEMA nexus_operator_v1 TO nexus_oauth_test_app')
            db.execute('GRANT SELECT,INSERT,UPDATE ON ALL TABLES IN SCHEMA nexus_operator_v1 TO nexus_oauth_test_app')
        # A fresh administrative adapter/connection reconstructs persisted state;
        # never pass the original in-memory approval directly to the login flow.
        loaded=self.load();self.assertEqual(self.approval,loaded)
        self.assertIsNot(self.approval,loaded)
        store=lab.store(connect)._storage;t=lab.now()
        intent=replace(self.f.fixture.intent,bootstrap=loaded,created_at=t,
            redirect_uri='https://fixture.invalid/operator/login/callback')
        store.put_intent(intent,t)
        intent=store.take_intent(intent.state_digest,intent.preauth_digest,intent.csrf_digest,lab.now())
        return intent
    def commit_login(self,intent,factory=connect):
        return lab.store(factory)._storage.commit_login(intent=intent,issuer='https://accounts.google.com',
            subject=self.approval.expected_subject,session_digest=b'l'*32,session_id='l'*43,csrf_token='c'*43,
            now=lab.now(),expires_at=self.approval.expires_at,deadline=self.approval.expires_at)
    def test_04_pending_login_waits_for_revocation_and_is_denied(self):
        intent=self.prepare_login()
        entered=threading.Event();release=threading.Event();pids=[]
        def login_connection():
            db=connect();pids.append(db.info.backend_pid);return db
        def login():
            return self.commit_login(intent,login_connection)
        with ThreadPoolExecutor(max_workers=2) as pool:
            revoked=pool.submit(self.revoke,self.actor(self.paused_factory(entered,release)))
            try:
                self.assertTrue(entered.wait(timeout=3),'Revocation reached COMMIT with bootstrap locked')
                logged=pool.submit(login);self.wait_lock(pids)
            finally:release.set()
            self.assertTrue(revoked.result(timeout=5))
            with self.assertRaises(OperatorStorageRejected):logged.result(timeout=5)
        self.assertEqual(0,self.scalar('SELECT count(*) FROM nexus_operator_v1.sessions'))
        self.assertEqual(0,self.scalar('SELECT count(*) FROM nexus_operator_v1.principals'))
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_operator_v1.bootstrap WHERE consumed_at IS NOT NULL'))
    def test_05_final_barrier_rolls_back_both_promotion_and_revocation(self):
        for action in ('promote','revoke'):
            if action=='revoke':self.promote()
            actor=self.actor();storage=actor._store._storage;original=storage._now;stages=[]
            def fail(cur,*args):
                stages.append(1)
                if len(stages)==2:raise ValueError('Synthetic final barrier after all writes')
                return original(cur,*args)
            with patch.object(storage,'_now',fail):
                with self.assertRaises(OperatorStorageRejected):getattr(self,action)(actor)
            self.assertEqual(2,len(stages),'Both mutations must precede final fault')
            self.assertEqual((0,0) if action=='promote' else (1,1),self.counts())
            self.assertTrue(self.scalar('SELECT active FROM nexus_identification_v1.supervisors'))
            self.assertEqual(0,self.scalar('SELECT count(*) FROM nexus_operator_v1.bootstrap WHERE consumed_at IS NOT NULL'))
    def test_06_actual_lock_wait_expires_approval(self):
        expiry=lab.now()+timedelta(seconds=1.5);approval=replace(self.approval,expires_at=expiry)
        stages=[];failures=[];pids=[]
        def factory():
            db=review_connect();pids.append(db.info.backend_pid);return ObservedConnection(db,stages)
        actor=self.actor(factory);storage=actor._store._storage;storage._now=observe_deadline(storage,failures)
        blocker=connect(admin=True);blocker.execute('SELECT supervisor_hash FROM nexus_identification_v1.supervisors FOR UPDATE')
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(self.promote,actor,approval)
            try:
                observed=False;limit=time.monotonic()+2
                while time.monotonic()<limit:
                    if pids:
                        with connect(admin=True) as db:row=db.execute('SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s',(pids[0],)).fetchone()
                        if row and row[0]=='Lock':observed=True;break
                    time.sleep(.01)
                self.assertTrue(observed);self.assertLess(lab.now(),expiry)
                while lab.now()<expiry+timedelta(milliseconds=30):time.sleep(.01)
            finally:blocker.rollback();blocker.close()
            with self.assertRaises(OperatorStorageRejected):future.result(timeout=5)
        self.assertEqual(1,len(failures),'Actual DB deadline, not lock timeout required')
        self.assertFalse(any(s.startswith('INSERT ') for s in stages));self.assertEqual((0,0),self.counts())
    def test_07_lost_real_commit_ack_persists_once_without_retry(self):
        calls=[]
        class LostAck:
            def __init__(self,db):self.db=db
            def __getattr__(self,n):return getattr(self.db,n)
            def commit(self):self.db.commit();raise TimeoutError('Synthetic lost ACK')
        def factory():calls.append(1);return LostAck(review_connect())
        with self.assertRaises(OperatorStorageRejected):self.promote(self.actor(factory))
        self.assertEqual(1,len(calls));self.assertEqual((1,1),self.counts())
        with self.assertRaises(OperatorStorageRejected):self.promote()
        with self.assertRaises(OperatorStorageRejected):self.revoke(self.actor(factory))
        self.assertEqual(2,len(calls));self.assertFalse(self.scalar('SELECT active FROM nexus_identification_v1.supervisors'))
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_operator_v1.bootstrap WHERE consumed_at IS NOT NULL'))

    def test_08_wrong_actual_isolation_rejected_before_authority_queries(self):
        for isolation in ('REPEATABLE READ','SERIALIZABLE'):
            for action in ('promote','revoke'):
                stages=[]
                def factory():
                    db=connect(admin=True)
                    db.execute('SET TRANSACTION ISOLATION LEVEL '+isolation)
                    db.execute('SET ROLE nexus_candidate_review_test')
                    return ObservedConnection(db,stages)
                with self.assertRaises(OperatorStorageRejected):getattr(self,action)(self.actor(factory))
                self.assertEqual(['SHOW transaction_isolation'],stages)
                self.assertEqual((0,0),self.counts())
                self.assertTrue(self.scalar('SELECT active FROM nexus_identification_v1.supervisors'))

    def test_09_login_first_positive_control_then_revocation_does_not_deactivate(self):
        intent=self.prepare_login()
        session=self.commit_login(intent)
        self.assertEqual(self.approval.expected_subject,session.context.expected_google_account)
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_operator_v1.sessions'))
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_operator_v1.principals'))
        with self.assertRaises(OperatorStorageRejected):self.load()
        self.assertTrue(self.revoke())
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_operator_v1.sessions WHERE revoked=FALSE'))
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_operator_v1.principals WHERE active=TRUE'))
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_identification_v1.candidate_approvals WHERE revoked_at IS NOT NULL'))

    def test_10_loader_exact_binding_and_revoked_state_with_positive_control(self):
        self.assertTrue(self.promote());self.assertEqual(self.approval,self.load())
        for changes in ({'approval_id':'other-approved-reference'},
                        {'challenge_digest':b'z'*32},{'browser_digest':b'z'*32},
                        {'supervisor_reference':'other-supervisor'}):
            with self.subTest(changes=tuple(changes)):
                with self.assertRaises(OperatorStorageRejected):self.load(**changes)
                self.assertEqual(self.approval,self.load(),'Negative request must not consume approval')
        self.assertEqual((1,1),self.counts())
        self.assertEqual(0,self.scalar('SELECT count(*) FROM nexus_operator_v1.bootstrap WHERE consumed_at IS NOT NULL'))
        self.assertTrue(self.revoke())
        with self.assertRaises(OperatorStorageRejected):self.load()
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_identification_v1.candidate_approvals WHERE revoked_at IS NOT NULL'))

    def test_11_loader_waits_on_bootstrap_then_checks_actual_deadline(self):
        self.approval=replace(self.approval,expires_at=lab.now()+timedelta(seconds=1.5))
        self.assertTrue(self.promote());self.assertEqual(self.approval,self.load())
        stages=[];failures=[];pids=[]
        def factory():
            db=review_connect();pids.append(db.info.backend_pid);return ObservedConnection(db,stages)
        actor=self.actor(factory);storage=actor._store._storage
        storage._now=observe_deadline(storage,failures)
        blocker=connect(admin=True)
        blocker.execute('SELECT approval_hash FROM nexus_operator_v1.bootstrap FOR UPDATE')
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(self.load,actor)
            try:
                self.wait_lock(pids)
                self.assertLess(lab.now(),self.approval.expires_at,'Lock observed before expiry')
                while lab.now()<self.approval.expires_at+timedelta(milliseconds=30):time.sleep(.01)
            finally:blocker.rollback();blocker.close()
            with self.assertRaises(OperatorStorageRejected):future.result(timeout=5)
        self.assertEqual(1,len(failures),'Actual DB expiry, not lock timeout or SQL/ACL failure')
        self.assertTrue(any('FROM nexus_identification_v1.candidate_approvals a' in q
                            and 'FOR UPDATE OF b' in q for q in stages))
        self.assertTrue(all(q.startswith(('SHOW ','SELECT ')) for q in stages))
        self.assertEqual((1,1),self.counts())
        self.assertEqual(0,self.scalar('SELECT count(*) FROM nexus_operator_v1.bootstrap WHERE consumed_at IS NOT NULL'))

if __name__=='__main__':unittest.main()
