"""Prepared REAL PG cases; explicit existing disposable Unix lab ONLY.

No server startup, download, DSN or cloud target. Fixtures apply DDL/grants only
inside the existing marked lab; executing this suite requires authorization.
Ordinary collection skips and is NOT integration evidence.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict,replace
from datetime import datetime,timedelta,timezone
import os
import threading
import time
import unittest
from unittest.mock import patch
import test_google_oauth_pg_real as pg
from test_google_operator_login_pg import Keys
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_adaptacao.google_operator_login import LoginIntent
from nexus_adaptacao.google_operator_identification import SupervisorChallenge,IdentificationIntent
from nexus_adaptacao.google_operator_identification_pg import PostgresOperatorIdentificationStore,SCHEMA_SQL
from nexus_adaptacao.google_operator_login_pg import OperatorStorageRejected

OPT_IN='local-synthetic-identification-only'
ENABLED=os.environ.get('NEXUS_PG_IDENTIFICATION_TESTS')==OPT_IN

def guard():
    if os.environ.get('NEXUS_PG_IDENTIFICATION_TESTS')!=OPT_IN:raise RuntimeError('Explicit identification lab required')
    if any(k.startswith('PG') for k in os.environ):raise RuntimeError('Ambient PostgreSQL settings forbidden')
    return pg.lab_root()

def connect(admin=False):
    guard()
    return pg.connect(admin=admin)

def now():return datetime.now(timezone.utc)

def store(factory=connect):return PostgresOperatorIdentificationStore(factory,EnvelopeCipher(Keys()),index_key=b'h'*32)

@unittest.skipUnless(pg.ENABLED and ENABLED,'Explicit disposable identification PG lab required; NOT executed')
class RealIdentificationPGTests(unittest.TestCase):
    def setUp(self):
        guard()
        with connect(admin=True) as db:
            if db.execute('SHOW listen_addresses').fetchone()[0]!='':raise RuntimeError('Unix-only lab required')
            if db.execute('SELECT current_database()').fetchone()[0]!=pg.DBNAME:raise RuntimeError('Wrong database')
            if not 160000<=int(db.execute('SHOW server_version_num').fetchone()[0])<170000:raise RuntimeError('PG16 required')
            flags=db.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=%s',(pg.APP,)).fetchone()
            if flags!=(False,False,False,False,False):raise RuntimeError('Restricted fixture role required')
            db.execute('DROP SCHEMA IF EXISTS nexus_identification_v1 CASCADE')
            db.execute(SCHEMA_SQL)
            db.execute('GRANT USAGE ON SCHEMA nexus_identification_v1 TO nexus_oauth_test_app')
            db.execute('GRANT SELECT ON ALL TABLES IN SCHEMA nexus_identification_v1 TO nexus_oauth_test_app')
            db.execute('GRANT UPDATE(lock_marker) ON nexus_identification_v1.supervisors TO nexus_oauth_test_app')
            db.execute('GRANT UPDATE(claimed_at) ON nexus_identification_v1.challenges TO nexus_oauth_test_app')
            db.execute('GRANT INSERT,UPDATE(claimed_at) ON nexus_identification_v1.intents TO nexus_oauth_test_app')
        self.addCleanup(self.cleanup)
        self.store=store();t=now()
        self.a=SupervisorChallenge('synthetic-supervisor',b'a'*32,b'b'*32,t,t+timedelta(minutes=4))
        self.intent=LoginIntent(b's'*32,b'p'*32,b'c'*32,'n'*43,'v'*43,'synthetic-client',
            'https://fixture.invalid/operator/identify/callback',t,self.a.expires_at,None,None)
        self.seed()
    def cleanup(self):
        guard()
        with connect(admin=True) as db:db.execute('DROP SCHEMA IF EXISTS nexus_identification_v1 CASCADE')
    def seed(self):
        guard();crypto=self.store._storage
        with connect(admin=True) as db:
            supervisor=crypto._index('identification-supervisor',[self.a.reference])
            db.execute('INSERT INTO nexus_identification_v1.supervisors(supervisor_hash,active) VALUES(%s,TRUE)',(supervisor,))
            db.execute('INSERT INTO nexus_identification_v1.challenges(challenge_hash,supervisor_hash,browser_hash,expires_at,key_id,nonce,ciphertext) VALUES(%s,%s,%s,%s,%s,%s,%s)',
                (self.a.challenge_digest,supervisor,self.a.browser_digest,self.a.expires_at,*crypto._seal('identification-supervisor',self.a.challenge_digest,asdict(self.a))))
    def claim(self,s=None):return (s or self.store).claim_supervisor(b'a'*32,b'b'*32,now())
    def prepare(self):self.claim();self.store.put_identification(IdentificationIntent(self.intent,self.a),now())
    def take(self,s=None):return (s or self.store).take_identification(b's'*32,b'p'*32,b'c'*32,b'a'*32,b'b'*32,now())
    def scalar(self,sql):
        with connect(admin=True) as db:return db.execute(sql).fetchone()[0]
    def race(self,action):
        barrier=threading.Barrier(4)
        def run(_):
            barrier.wait(timeout=10)
            try:action(store());return True
            except OperatorStorageRejected:return False
        with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(run,range(4)))
        self.assertEqual(1,sum(results))
    def test_01_real_acl_allows_lock_but_denies_authority_mutations(self):
        import psycopg
        self.claim() # Actual FOR UPDATE succeeds with marker-only permission.
        statements=[
            'UPDATE nexus_identification_v1.supervisors SET active=FALSE',
            "UPDATE nexus_identification_v1.supervisors SET supervisor_hash=decode(repeat('11',32),'hex')",
            'UPDATE nexus_identification_v1.challenges SET revoked=TRUE',
            'INSERT INTO nexus_identification_v1.supervisors(supervisor_hash,active) SELECT supervisor_hash,FALSE FROM nexus_identification_v1.supervisors',
            'CREATE TABLE nexus_identification_v1.forbidden(x integer)']
        for sql in statements:
            with self.subTest(sql=sql.split()[0]),connect() as db:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):db.execute(sql)
                db.rollback()
        self.assertTrue(self.scalar('SELECT active FROM nexus_identification_v1.supervisors'))
    def test_02_concurrent_supervisor_claim_has_one_winner(self):
        self.race(self.claim)
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_identification_v1.challenges WHERE claimed_at IS NOT NULL'))
    def test_03_concurrent_callback_has_one_winner(self):
        self.prepare();self.race(self.take)
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_identification_v1.intents WHERE claimed_at IS NOT NULL'))
    def test_04_supervisor_revocation_after_begin_denies_and_burns(self):
        self.prepare()
        with connect(admin=True) as db:db.execute('UPDATE nexus_identification_v1.supervisors SET active=FALSE')
        with self.assertRaises(OperatorStorageRejected):self.take()
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_identification_v1.intents WHERE claimed_at IS NOT NULL'))
    def test_05_final_failure_rolls_back_insert(self):
        self.claim();original=self.store._storage._now;checks=[]
        def fail_after_insert(cur,*args):
            checks.append(1)
            if len(checks)==2:raise ValueError('Synthetic final barrier')
            return original(cur,*args)
        with patch.object(self.store._storage,'_now',fail_after_insert):
            with self.assertRaises(OperatorStorageRejected):self.store.put_identification(IdentificationIntent(self.intent,self.a),now())
        self.assertEqual(2,len(checks))
        self.assertEqual(0,self.scalar('SELECT count(*) FROM nexus_identification_v1.intents'))
    def test_06_commit_ack_lost_burns_without_candidate_or_retry(self):
        self.prepare();calls=[]
        class LostAck:
            def __init__(self,db):self.db=db
            def __getattr__(self,name):return getattr(self.db,name)
            def commit(self):self.db.commit();raise TimeoutError('synthetic lost acknowledgement')
        def factory():calls.append(1);return LostAck(connect())
        with self.assertRaises(OperatorStorageRejected):self.take(store(factory))
        self.assertEqual(1,len(calls))
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_identification_v1.intents WHERE claimed_at IS NOT NULL'))
        with self.assertRaises(OperatorStorageRejected):self.take()
    def test_07_foreign_browser_cannot_consume_real_intent(self):
        self.prepare()
        with self.assertRaises(OperatorStorageRejected):self.store.take_identification(b's'*32,b'p'*32,b'c'*32,b'a'*32,b'z'*32,now())
        self.assertEqual(0,self.scalar('SELECT count(*) FROM nexus_identification_v1.intents WHERE claimed_at IS NOT NULL'))
        self.assertEqual(self.a,self.take().supervision)
    def test_08_challenge_revocation_after_begin_denies(self):
        self.prepare()
        with connect(admin=True) as db:db.execute('UPDATE nexus_identification_v1.challenges SET revoked=TRUE')
        with self.assertRaises(OperatorStorageRejected):self.take()
        self.assertEqual(1,self.scalar('SELECT count(*) FROM nexus_identification_v1.intents WHERE claimed_at IS NOT NULL'))

    def test_09_real_lock_wait_uses_fresh_deadline(self):
        from test_google_operator_login_pg_real import ObservedConnection,observe_deadline
        expiry=now()+timedelta(seconds=1.5)
        self.a=replace(self.a,expires_at=expiry)
        crypto=self.store._storage
        with connect(admin=True) as db:
            db.execute('UPDATE nexus_identification_v1.challenges SET expires_at=%s,key_id=%s,nonce=%s,ciphertext=%s',
                (expiry,*crypto._seal('identification-supervisor',self.a.challenge_digest,asdict(self.a))))
        stages=[];failures=[];pids=[]
        def factory():
            db=connect();pids.append(db.info.backend_pid);return ObservedConnection(db,stages)
        candidate=store(factory)
        candidate._storage._now=observe_deadline(candidate._storage,failures)
        blocker=connect(admin=True)
        blocker.execute('SELECT challenge_hash FROM nexus_identification_v1.challenges FOR UPDATE')
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(self.claim,candidate)
            try:
                observed=False;limit=time.monotonic()+2
                while time.monotonic()<limit:
                    if pids:
                        with connect(admin=True) as db:
                            row=db.execute('SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s',(pids[0],)).fetchone()
                        if row and row[0]=='Lock':observed=True;break
                    time.sleep(.01)
                self.assertTrue(observed,'Must observe actual PG lock wait, not an expired fixture')
                self.assertLess(now(),expiry,'Intent must still be valid while actual lock wait is observed')
                while now()<expiry+timedelta(milliseconds=30):time.sleep(.01)
            finally:
                blocker.rollback();blocker.close()
            with self.assertRaises(OperatorStorageRejected):future.result(timeout=5)
        self.assertEqual(1,len(failures),'Must be observed DB deadline failure, not lock_timeout')
        self.assertFalse(any(q.startswith('UPDATE ') for q in stages))
        self.assertEqual(0,self.scalar('SELECT count(*) FROM nexus_identification_v1.challenges WHERE claimed_at IS NOT NULL'))

if __name__=='__main__':unittest.main()
