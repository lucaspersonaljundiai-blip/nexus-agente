"""Opt-in REAL operator PostgreSQL tests; not executed by ordinary collection.

Only the pre-existing marked disposable Unix-socket lab is accepted. This module
never starts a server or accepts a DSN. Setup/cleanup destructively reset ONLY
nexus_operator_v1 inside that lab. Approval rows below are synthetic fixtures,
not a production provisioning API. Google, credentials and Render are not used.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import hashlib
import os
import threading
import time
import unittest
from unittest.mock import patch

import test_google_oauth_pg_real as pg
from test_google_operator_login_pg import Keys, ISSUER
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_adaptacao.google_operator_login import LoginIntent, SupervisedFirstAdmin
from nexus_adaptacao.google_operator_login_http import BrowserCallbackState
from nexus_adaptacao.google_operator_login_pg import (
    PostgresOperatorLoginStore, OperatorStorageRejected, SCHEMA_SQL)

OPT_IN = 'local-synthetic-operator-login-only'
ENABLED = os.environ.get('NEXUS_PG_OPERATOR_LOGIN_TESTS') == OPT_IN


def operator_lab():
    if os.environ.get('NEXUS_PG_OPERATOR_LOGIN_TESTS') != OPT_IN:
        raise RuntimeError('Explicit operator login disposable lab required')
    return pg.lab_root()


def connect(admin=False):
    operator_lab()  # Before even delegating to the original connector.
    return pg.connect(admin=admin)


def utcnow():
    return datetime.now(timezone.utc)


def digest(value):
    return hashlib.sha256(value.encode()).digest()


def storage():
    return PostgresOperatorLoginStore(connect, EnvelopeCipher(Keys()), index_key=b'h'*32)


class ObservedCursor:
    """Records successful SQL stages only, never parameter values or secrets."""
    def __init__(self, cursor, stages):
        self.cursor, self.stages = cursor, stages
        self.last_sql = None
        self.clock_value = None

    def execute(self, sql, params=()):
        result = self.cursor.execute(sql, params)
        self.last_sql = sql
        self.stages.append(sql)
        return result

    def fetchone(self):
        row = self.cursor.fetchone()
        if self.last_sql == 'SELECT clock_timestamp()':
            self.clock_value = row[0] if row else None
        return row

    def __getattr__(self, name):return getattr(self.cursor, name)


class ObservedConnection:
    def __init__(self, connection, stages):
        self.connection, self.stages = connection, stages

    def cursor(self):return ObservedCursor(self.connection.cursor(), self.stages)
    def __getattr__(self, name):return getattr(self.connection, name)


def observe_deadline(store, failures):
    original = store._now
    def checked(cur, minimum=None, deadline=None):
        try:
            return original(cur, minimum, deadline)
        except ValueError:
            # A SQL timeout is not ValueError and cannot create this evidence.
            if (deadline is not None and cur.clock_value is not None
                    and cur.clock_value >= deadline
                    and (minimum is None or cur.clock_value >= minimum)):
                failures.append(tuple(cur.stages))
            raise
    return checked


@unittest.skipUnless(pg.ENABLED and ENABLED,
                     'Explicit operator PostgreSQL disposable lab required; NOT executed')
class RealOperatorLoginPostgresTests(unittest.TestCase):
    def setUp(self):
        operator_lab()
        with connect(admin=True) as db:
            # Refuse destructive setup unless the actual server is local-only.
            if db.execute('SHOW listen_addresses').fetchone()[0] != '':
                raise RuntimeError('Unix-socket-only server required')
            if db.execute('SELECT current_database()').fetchone()[0] != pg.DBNAME:
                raise RuntimeError('Dedicated database required')
            db.execute('DROP SCHEMA IF EXISTS nexus_operator_v1 CASCADE')
            db.execute(SCHEMA_SQL)
            db.execute('GRANT USAGE ON SCHEMA nexus_operator_v1 TO nexus_oauth_test_app')
            db.execute('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA nexus_operator_v1 TO nexus_oauth_test_app')
        self.addCleanup(self.cleanup_schema)
        self.store = storage()
        self.now = utcnow()
        self.approval = SupervisedFirstAdmin('approval-fixture', 'subject-fixture',
            'operator-fixture', 'clinic-fixture', 'calendar-fixture', self.now+timedelta(minutes=10))
        self.seed_approval(self.approval)

    def cleanup_schema(self):
        operator_lab()
        with connect(admin=True) as db:
            if db.execute('SHOW listen_addresses').fetchone()[0] != '':
                raise RuntimeError('Unix-socket-only server required')
            if db.execute('SELECT current_database()').fetchone()[0] != pg.DBNAME:
                raise RuntimeError('Dedicated database required')
            db.execute('DROP SCHEMA IF EXISTS nexus_operator_v1 CASCADE')

    def seed_approval(self, approval):
        operator_lab()
        locator = self.store._index('approval', [approval.approval_id])
        envelope = self.store._seal('operator-bootstrap', locator, asdict(approval))
        with connect(admin=True) as db:
            db.execute('INSERT INTO nexus_operator_v1.bootstrap '
                '(approval_hash,expires_at,key_id,nonce,ciphertext) VALUES (%s,%s,%s,%s,%s)',
                (locator, approval.expires_at, *envelope))

    def intent(self, tag='one', bootstrap=True, previous=None):
        return LoginIntent(digest('state-'+tag), digest('browser-'+tag), digest('csrf-'+tag),
            'n'*43, 'v'*43, 'fixture.apps.googleusercontent.com',
            'https://fixture.invalid/operator/callback', self.now,
            self.now+timedelta(minutes=5), self.approval if bootstrap else None, previous)

    def prepare(self, intent):
        self.store.put_intent(intent, self.now)
        return self.store.take_intent(intent.state_digest, intent.preauth_digest,
                                      intent.csrf_digest, self.now)

    def arguments(self, intent, tag='session', **changes):
        result = dict(intent=intent, issuer=ISSUER,
            subject=intent.bootstrap.expected_subject if intent.bootstrap else 'subject-fixture',
            session_digest=digest(tag), session_id=tag.ljust(43, 's'), csrf_token='t'*43,
            now=self.now, expires_at=self.now+timedelta(minutes=15), deadline=intent.expires_at)
        result.update(changes)
        return result

    def count(self, table):
        if table not in ('login_intents', 'principals', 'sessions', 'bootstrap',
                         'browser_starts', 'browser_callbacks'):
            raise ValueError('Fixed tables only')
        with connect() as db:
            return db.execute('SELECT count(*) FROM nexus_operator_v1.'+table).fetchone()[0]

    def approval_consumed(self):
        with connect() as db:
            return db.execute('SELECT count(*) FROM nexus_operator_v1.bootstrap '
                              'WHERE consumed_at IS NOT NULL').fetchone()[0]

    def race(self, actions):
        barrier = threading.Barrier(len(actions))
        def run(action):
            barrier.wait(timeout=10)
            try:
                action()
                return True
            except OperatorStorageRejected:
                return False
        with ThreadPoolExecutor(max_workers=len(actions)) as pool:
            return list(pool.map(run, actions))

    def test_01_least_privilege_and_actual_server(self):
        with connect() as db:
            self.assertEqual(pg.APP, db.execute('SELECT current_user').fetchone()[0])
            self.assertFalse(db.execute("SELECT has_schema_privilege(current_user,'nexus_operator_v1','CREATE')").fetchone()[0])
            self.assertEqual((False,)*5, db.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls '
                'FROM pg_roles WHERE rolname=current_user').fetchone())
            self.assertTrue(db.execute('SHOW server_version').fetchone()[0].startswith('16.'))

    def test_02_claim_concurrency_has_one_winner(self):
        intent=self.intent(); self.store.put_intent(intent,self.now)
        def claim():
            storage().take_intent(intent.state_digest,intent.preauth_digest,intent.csrf_digest,self.now)
        self.assertEqual(1,sum(self.race([claim]*6)))

    def test_03_foreign_browser_cannot_burn_rightful_claim(self):
        intent=self.intent(); self.store.put_intent(intent,self.now)
        with self.assertRaises(OperatorStorageRejected):
            self.store.take_intent(intent.state_digest,digest('foreign'),intent.csrf_digest,self.now)
        self.assertEqual(intent,self.store.take_intent(intent.state_digest,intent.preauth_digest,intent.csrf_digest,self.now))

    def test_04_concurrent_distinct_intents_same_approval_one_admin(self):
        intents=[self.prepare(self.intent(str(i))) for i in range(6)]
        actions=[lambda i=i:storage().commit_login(**self.arguments(i,i.state_digest.hex())) for i in intents]
        self.assertEqual(1,sum(self.race(actions)))
        self.assertEqual(1,self.count('principals'));self.assertEqual(1,self.count('sessions'))
        self.assertEqual(1,self.approval_consumed())

    def test_05_distinct_approvals_cannot_replace_same_clinic(self):
        first=self.prepare(self.intent())
        other=replace(self.approval,approval_id='approval-two',expected_subject='subject-two')
        self.seed_approval(other)
        second=self.prepare(replace(self.intent('two'),bootstrap=other))
        self.assertEqual(1,sum(self.race([
            lambda:storage().commit_login(**self.arguments(first,'first')),
            lambda:storage().commit_login(**self.arguments(second,'second'))])))
        self.assertEqual(1,self.count('principals'));self.assertEqual(1,self.count('sessions'))
        self.assertEqual(1,self.approval_consumed())

    def test_06_session_rotation_replay_and_revocation(self):
        first=self.prepare(self.intent())
        self.store.commit_login(**self.arguments(first,'old'))
        second=self.prepare(self.intent('next',bootstrap=False,previous=digest('old')))
        result=self.store.commit_login(**self.arguments(second,'new'))
        self.assertIsNone(self.store.load_session_by_digest(digest('old')))
        self.assertEqual(result,self.store.load_session_by_digest(digest('new')))
        with self.assertRaises(OperatorStorageRejected):
            self.store.commit_login(**self.arguments(second,'replay'))
        with connect(admin=True) as db:
            db.execute('UPDATE nexus_operator_v1.principals SET active=FALSE')
        self.assertIsNone(self.store.load_session_by_digest(digest('new')))

    def test_07_unique_session_failure_rolls_back_old_revocation(self):
        first=self.prepare(self.intent());self.store.commit_login(**self.arguments(first,'old'))
        second=self.prepare(self.intent('next',bootstrap=False,previous=digest('old')))
        with self.assertRaises(OperatorStorageRejected):
            self.store.commit_login(**self.arguments(second,'old'))
        self.assertIsNotNone(self.store.load_session_by_digest(digest('old')))
        with connect() as db:
            self.assertIsNone(db.execute('SELECT completed_at FROM nexus_operator_v1.login_intents '
                'WHERE state_hash=%s',(second.state_digest,)).fetchone()[0])
        self.assertEqual(1,self.count('sessions'))

    def test_08_lock_wait_crossing_deadline_rolls_back_bootstrap(self):
        intent=self.prepare(self.intent()); deadline=utcnow()+timedelta(seconds=2)
        lock=connect(admin=True)
        try:
            lock.execute('SELECT approval_hash FROM nexus_operator_v1.bootstrap FOR UPDATE')
            started=threading.Event(); backend=[];stages=[];deadline_failures=[]
            def observed_connect():
                db=connect();backend.append(db.info.backend_pid);started.set()
                return ObservedConnection(db,stages)
            def attempt():
                store=PostgresOperatorLoginStore(observed_connect,EnvelopeCipher(Keys()),index_key=b'h'*32)
                with patch.object(store,'_now',side_effect=observe_deadline(store,deadline_failures)),self.assertRaises(OperatorStorageRejected):
                    store.commit_login(**self.arguments(intent,deadline=deadline))
            with ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(attempt);self.assertTrue(started.wait(5))
                observed=False
                while utcnow()<deadline:
                    # Clear the statistics snapshot on each poll. Assert a real
                    # server lock wait, not merely a thread scheduled too late.
                    lock.execute('SELECT pg_stat_clear_snapshot()')
                    row=lock.execute('SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s',
                                     (backend[0],)).fetchone()
                    if row and row[0]=='Lock':observed=True;break
                    time.sleep(0.01)
                time.sleep(max(0,(deadline-utcnow()).total_seconds())+0.1)
                lock.rollback();future.result(timeout=10)
                self.assertTrue(observed,'Expected real PostgreSQL row lock wait')
                self.assertEqual(1,len(deadline_failures),'Must reject at deadline, not lock timeout')
                self.assertIn('FROM nexus_operator_v1.bootstrap',deadline_failures[0][-2])
                self.assertEqual('SELECT clock_timestamp()',deadline_failures[0][-1])
        finally:
            lock.rollback();lock.close()
        self.assertEqual(0,self.count('principals'));self.assertEqual(0,self.count('sessions'))
        self.assertEqual(0,self.approval_consumed())

    def test_09_final_clock_barrier_rolls_back_all_writes(self):
        intent=self.prepare(self.intent());deadline=utcnow()+timedelta(seconds=2)
        stages=[];deadline_failures=[];sealed=[]
        store=PostgresOperatorLoginStore(lambda:ObservedConnection(connect(),stages),
                                         EnvelopeCipher(Keys()),index_key=b'h'*32)
        original=store._seal
        def delayed(purpose,*args):
            result=original(purpose,*args)
            if purpose=='operator-session':
                sealed.append(purpose)
                time.sleep(max(0,(deadline-utcnow()).total_seconds())+0.1)
            return result
        with patch.object(store,'_seal',side_effect=delayed),patch.object(store,'_now',side_effect=observe_deadline(store,deadline_failures)):
            with self.assertRaises(OperatorStorageRejected):
                store.commit_login(**self.arguments(intent,deadline=deadline))
        self.assertEqual(['operator-session'],sealed,'Session seal must actually be reached')
        self.assertEqual(1,len(deadline_failures),'Must reject at final deadline clock')
        last=deadline_failures[0][-4:]
        self.assertEqual(4,len(last))
        self.assertTrue(last[0].startswith('INSERT INTO nexus_operator_v1.sessions '))
        self.assertTrue(last[1].startswith('UPDATE nexus_operator_v1.bootstrap '))
        self.assertTrue(last[2].startswith('UPDATE nexus_operator_v1.login_intents '))
        self.assertEqual('SELECT clock_timestamp()',last[3])
        self.assertEqual(0,self.count('principals'));self.assertEqual(0,self.count('sessions'))
        self.assertEqual(0,self.approval_consumed())

    def test_10_browser_start_concurrency_foreign_csrf_and_replay(self):
        self.store.put_start(digest('cookie'),digest('csrf'),self.now+timedelta(minutes=5),self.now)
        with self.assertRaises(OperatorStorageRejected):
            self.store.consume_start(digest('cookie'),digest('foreign'),self.now)
        def consume():storage().consume_start(digest('cookie'),digest('csrf'),self.now)
        self.assertEqual(1,sum(self.race([consume]*6)))
        self.assertEqual(0,self.count('browser_starts'))

    def test_11_callback_encryption_tamper_and_ttl(self):
        key=digest('preauth');state=BrowserCallbackState('secret-csrf-fixture',self.now+timedelta(minutes=5))
        self.store.put_callback(key,state,self.now)
        self.assertEqual(state,self.store.load_callback(key,self.now))
        with connect(admin=True) as db:
            cipher=bytes(db.execute('SELECT ciphertext FROM nexus_operator_v1.browser_callbacks').fetchone()[0])
            self.assertNotIn(state.csrf_token.encode(),cipher)
            db.execute('UPDATE nexus_operator_v1.browser_callbacks SET ciphertext=%s',(b'corrupt',))
        with self.assertRaises(OperatorStorageRejected):self.store.load_callback(key,self.now)
        with connect(admin=True) as db:
            db.execute("UPDATE nexus_operator_v1.browser_callbacks SET expires_at=clock_timestamp()-interval '1 second'")
        self.assertIsNone(self.store.load_callback(key,self.now))

    def test_12_intent_ciphertext_and_expired_rightful_claim_burns(self):
        intent=self.intent();self.store.put_intent(intent,self.now)
        with connect(admin=True) as db:
            cipher=bytes(db.execute('SELECT ciphertext FROM nexus_operator_v1.login_intents').fetchone()[0])
            self.assertNotIn(intent.verifier.encode(),cipher)
            self.assertNotIn(intent.bootstrap.expected_subject.encode(),cipher)
            db.execute("UPDATE nexus_operator_v1.login_intents SET expires_at=clock_timestamp()-interval '1 second'")
        with self.assertRaises(OperatorStorageRejected):
            self.store.take_intent(intent.state_digest,intent.preauth_digest,intent.csrf_digest,self.now)
        with connect() as db:
            self.assertIsNotNone(db.execute('SELECT claimed_at FROM nexus_operator_v1.login_intents').fetchone()[0])


if __name__=='__main__':unittest.main()
