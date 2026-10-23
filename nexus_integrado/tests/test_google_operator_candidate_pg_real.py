"""Prepared REAL PG intake tests; marked Unix-only disposable PR70 lab ONLY.

No lifecycle/install/DSN. Fixtures execute DDL/ACL only after all existing gates.
Collection skips by default and is NOT a PostgreSQL result.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import timedelta
import os
import threading
import time
import unittest
from unittest.mock import patch
import test_google_operator_identification_pg_real as lab
from nexus_adaptacao.google_operator_candidate_pg import PostgresIdentificationCandidateIntake, SCHEMA_SQL
from nexus_adaptacao.google_operator_identification import VerifiedIdentityCandidate, IdentificationIntent
from nexus_adaptacao.google_operator_login_pg import OperatorStorageRejected

OPT_IN='local-synthetic-candidate-intake-only'
ENABLED=os.environ.get('NEXUS_PG_CANDIDATE_TESTS')==OPT_IN

def guard():
    if os.environ.get('NEXUS_PG_CANDIDATE_TESTS')!=OPT_IN:
        raise RuntimeError('Explicit candidate intake lab required')
    return lab.guard()

def connect(admin=False):
    guard();return lab.connect(admin=admin)

@unittest.skipUnless(ENABLED and lab.ENABLED and lab.pg.ENABLED,
                    'Explicit disposable candidate PG lab required; NOT executed')
class RealCandidatePGTests(unittest.TestCase):
    def setUp(self):
        guard()
        self.fixture=lab.RealIdentificationPGTests(methodName='runTest')
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        with connect(admin=True) as db:
            db.execute(SCHEMA_SQL)
            db.execute('GRANT INSERT ON nexus_identification_v1.candidates TO nexus_oauth_test_app')
        self.fixture.prepare();self.fixture.take()
        self.candidate=VerifiedIdentityCandidate(self.fixture.a.reference,self.fixture.a.challenge_digest,
            'https://accounts.google.com','synthetic-subject',lab.now(),self.fixture.a.expires_at)
    def sink(self,store=None,challenge=None,browser=None):
        return PostgresIdentificationCandidateIntake(identification_store=store or self.fixture.store,
            challenge_digest=challenge or self.fixture.a.challenge_digest,
            browser_digest=browser or self.fixture.a.browser_digest,clock=lab.now)
    def count(self):
        with connect(admin=True) as db:return db.execute('SELECT count(*) FROM nexus_identification_v1.candidates').fetchone()[0]
    def test_01_minimum_acl_inserts_but_cannot_read_mutate_or_grant(self):
        import psycopg
        self.assertIs(True,self.sink()(self.candidate))
        statements=['SELECT * FROM nexus_identification_v1.candidates',
            'UPDATE nexus_identification_v1.candidates SET ciphertext=ciphertext',
            'DELETE FROM nexus_identification_v1.candidates',
            'UPDATE nexus_identification_v1.supervisors SET active=FALSE',
            'UPDATE nexus_identification_v1.challenges SET revoked=TRUE']
        for sql in statements:
            with self.subTest(statement=sql.split()[0]),connect() as db:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):db.execute(sql)
                db.rollback()
        self.assertEqual(1,self.count())
    def test_02_same_supervisor_two_challenges_do_not_cross(self):
        a=replace(self.fixture.a,challenge_digest=b'x'*32,browser_digest=b'y'*32)
        intent=replace(self.fixture.intent,state_digest=b'z'*32,preauth_digest=b'q'*32,csrf_digest=b'r'*32)
        crypto=self.fixture.store._storage
        with connect(admin=True) as db:
            db.execute('INSERT INTO nexus_identification_v1.challenges(challenge_hash,supervisor_hash,browser_hash,expires_at,key_id,nonce,ciphertext) VALUES(%s,%s,%s,%s,%s,%s,%s)',
                (a.challenge_digest,crypto._index('identification-supervisor',[a.reference]),a.browser_digest,a.expires_at,
                 *crypto._seal('identification-supervisor',a.challenge_digest,asdict(a))))
        self.fixture.store.claim_supervisor(a.challenge_digest,a.browser_digest,lab.now())
        self.fixture.store.put_identification(IdentificationIntent(intent,a),lab.now())
        self.fixture.store.take_identification(intent.state_digest,intent.preauth_digest,intent.csrf_digest,a.challenge_digest,a.browser_digest,lab.now())
        second=self.sink(challenge=a.challenge_digest,browser=a.browser_digest)
        with self.assertRaises(OperatorStorageRejected):second(self.candidate)
        self.assertEqual(0,self.count())
        self.assertTrue(self.sink()(self.candidate))
        self.assertTrue(second(replace(self.candidate,challenge_digest=a.challenge_digest)))
        self.assertEqual(2,self.count())
    def test_03_concurrent_intake_commits_exactly_one(self):
        barrier=threading.Barrier(4)
        def attempt(_):
            sink=self.sink(store=lab.store(connect));barrier.wait(timeout=10)
            try:return sink(self.candidate)
            except OperatorStorageRejected:return False
        with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(attempt,range(4)))
        self.assertEqual(1,sum(results));self.assertEqual(1,self.count())
    def test_04_current_revocation_or_inactive_supervisor_denies(self):
        for table,field in (('challenges','revoked'),('supervisors','active')):
            with self.subTest(field=field):
                if field=='active':self.setUp() # Fresh disposable schema, never un-revoke a challenge.
                with connect(admin=True) as db:
                    db.execute(f'UPDATE nexus_identification_v1.{table} SET {field}=%s',(field=='revoked',))
                with self.assertRaises(OperatorStorageRejected):self.sink()(self.candidate)
                self.assertEqual(0,self.count())
    def test_05_final_barrier_rolls_back_successful_insert(self):
        storage=self.fixture.store._storage;original=storage._now;checks=[]
        def fail_after_insert(cur,*args):
            checks.append(1)
            if len(checks)==2:raise ValueError('Synthetic final transaction barrier')
            return original(cur,*args)
        with patch.object(storage,'_now',fail_after_insert):
            with self.assertRaises(OperatorStorageRejected):self.sink()(self.candidate)
        self.assertEqual(2,len(checks),'Second clock is reached only after INSERT succeeded')
        self.assertEqual(0,self.count())
    def test_06_real_commit_lost_ack_no_retry_or_duplicate(self):
        calls=[]
        class LostAck:
            def __init__(self,db):self.db=db
            def __getattr__(self,name):return getattr(self.db,name)
            def commit(self):self.db.commit();raise TimeoutError('synthetic lost ACK')
        def factory():calls.append(1);return LostAck(connect())
        with self.assertRaises(OperatorStorageRejected):self.sink(store=lab.store(factory))(self.candidate)
        self.assertEqual(1,len(calls));self.assertEqual(1,self.count())
        with self.assertRaises(OperatorStorageRejected):self.sink()(self.candidate)
        self.assertEqual(1,self.count())
    def test_07_lock_wait_expires_candidate_before_insert(self):
        from test_google_operator_login_pg_real import ObservedConnection,observe_deadline
        expiry=lab.now()+timedelta(seconds=1.5)
        candidate=replace(self.candidate,expires_at=expiry)
        stages=[];failures=[];pids=[]
        def factory():
            db=connect();pids.append(db.info.backend_pid);return ObservedConnection(db,stages)
        storage=lab.store(factory)
        storage._storage._now=observe_deadline(storage._storage,failures)
        blocker=connect(admin=True)
        blocker.execute('SELECT challenge_hash FROM nexus_identification_v1.challenges FOR UPDATE')
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(self.sink(store=storage),candidate)
            try:
                observed=False;limit=time.monotonic()+2
                while time.monotonic()<limit:
                    if pids:
                        with connect(admin=True) as db:
                            row=db.execute('SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s',(pids[0],)).fetchone()
                        if row and row[0]=='Lock':observed=True;break
                    time.sleep(.01)
                self.assertTrue(observed,'Actual PG lock wait required')
                self.assertLess(lab.now(),expiry,'Candidate must still be valid while lock observed')
                while lab.now()<expiry+timedelta(milliseconds=30):time.sleep(.01)
            finally:blocker.rollback();blocker.close()
            with self.assertRaises(OperatorStorageRejected):future.result(timeout=5)
        self.assertEqual(1,len(failures),'DB deadline failure required, not lock timeout')
        self.assertFalse(any(q.startswith('INSERT ') for q in stages));self.assertEqual(0,self.count())

if __name__=='__main__':unittest.main()
