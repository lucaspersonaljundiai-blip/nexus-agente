"""SQL/transaction-call/real AES tests against scripted DBAPI, NOT a PostgreSQL server.

The fake does NOT implement database locks/constraints/rollback/durability. Tests
assert the adapter's requests and decisions, never claim real PG concurrency.
"""
from dataclasses import asdict,replace
from datetime import datetime,timedelta,timezone
import unittest

from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore,OperatorStorageRejected,SCHEMA_SQL
from nexus_adaptacao.google_operator_login import LoginIntent,SupervisedFirstAdmin
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_operator_session import AuthenticatedOperatorSession
from nexus_adaptacao.google_operator_login_http import BrowserCallbackState
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher

NOW=datetime(2026,10,23,15,tzinfo=timezone.utc)
ISSUER='https://accounts.google.com'


class Keys:
    def __init__(self):self.calls=0
    def active(self):self.calls+=1;return 'fixture-key',b'k'*32
    def get(self,key_id):
        self.calls+=1
        if key_id!='fixture-key':raise ValueError('SECRET KEY ERROR')
        return b'k'*32


class ScriptDB:
    """Recording stub; deliberately not an in-memory imitation of PG."""
    autocommit=False
    def __init__(self,steps):
        self.steps=list(steps);self.queries=[];self.row=None;self.rowcount=1
        self.commits=0;self.rollbacks=0;self.closed=False;self.cursor_closed=False
        self.commit_error=False
    def cursor(self):return self
    def execute(self,sql,params=()):
        self.queries.append((sql,params))
        if not self.steps:raise AssertionError('Unexpected SQL')
        expected,result=self.steps.pop(0)
        if expected not in sql:raise AssertionError('Wrong SQL sequence '+expected)
        if isinstance(result,Exception):raise result
        self.row=result;self.rowcount=1
    def fetchone(self):return self.row
    def commit(self):
        self.commits+=1
        if self.commit_error:raise TimeoutError('DSN SECRET UNCERTAIN')
        if self.steps:raise AssertionError('Unexecuted expected SQL')
    def rollback(self):self.rollbacks+=1
    def close(self):
        if not self.cursor_closed:self.cursor_closed=True
        else:self.closed=True


class OperatorPGTests(unittest.TestCase):
    def setUp(self):
        self.keys=Keys();self.cipher=EnvelopeCipher(self.keys)
        self.connect_calls=0;self.db=None
        def connect():self.connect_calls+=1;return self.db
        self.store=PostgresOperatorLoginStore(connect,self.cipher,index_key=b'h'*32)
        self.approval=SupervisedFirstAdmin('approval-fixture','subject-fixture','operator-fixture',
            'clinic-fixture','calendar-fixture',NOW+timedelta(minutes=10))
        self.intent=LoginIntent(b's'*32,b'b'*32,b'c'*32,'n'*43,'v'*43,
            'fixture.apps.googleusercontent.com','https://fixture.invalid/operator/callback',
            NOW,NOW+timedelta(minutes=5),self.approval,None)
        self.subject_hash=self.store._index('subject',[ISSUER,'subject-fixture'])
        self.clinic_hash=self.store._index('clinic',['clinic-fixture'])
        self.approval_hash=self.store._index('approval',['approval-fixture'])
        self.principal=dict(issuer=ISSUER,subject='subject-fixture',operator_id='operator-fixture',
            clinic_id='clinic-fixture',calendar_id='calendar-fixture',google_link_authorized=True)
        self.context=OperatorContext('z'*43,'operator-fixture','clinic-fixture','calendar-fixture',
            'subject-fixture','t'*43,NOW+timedelta(minutes=15))
        self.record=AuthenticatedOperatorSession(self.context,NOW,False,True)

    def clock(self,when=NOW):return ('SELECT clock_timestamp()', (when,))
    def use(self,steps):self.db=ScriptDB(steps);return self.db
    def intent_row(self,intent=None):
        intent=intent or self.intent
        return (intent.expires_at,*self.store._seal('operator-login-intent',intent.state_digest,asdict(intent)),NOW,None)
    def approval_row(self,consumed=None):
        return (self.approval.expires_at,consumed,*self.store._seal('operator-bootstrap',self.approval_hash,asdict(self.approval)))
    def principal_row(self,active=True):
        return (self.clinic_hash,active,*self.store._seal('operator-principal',self.subject_hash,self.principal))
    def session_row(self,digest=b'o'*32,revoked=False):
        return (self.subject_hash,self.context.expires_at,revoked,*self.store._seal('operator-session',digest,asdict(self.record)))
    def arguments(self,intent=None):
        return dict(intent=intent or self.intent,issuer=ISSUER,subject='subject-fixture',
            session_digest=b'x'*32,session_id='z'*43,csrf_token='t'*43,now=NOW,
            expires_at=NOW+timedelta(minutes=15),deadline=NOW+timedelta(minutes=5))
    def bootstrap_steps(self,last_clock=NOW):
        return [('FROM nexus_operator_v1.login_intents',self.intent_row()),self.clock(),
                ('FROM nexus_operator_v1.bootstrap',self.approval_row()),self.clock(),
                ('INSERT INTO nexus_operator_v1.principals',None),self.clock(),
                ('INSERT INTO nexus_operator_v1.sessions',None),
                ('UPDATE nexus_operator_v1.bootstrap',None),
                ('UPDATE nexus_operator_v1.login_intents',None),self.clock(last_clock)]
    def denied(self,fn):
        with self.assertRaises(OperatorStorageRejected) as got:fn()
        self.assertNotIn('SECRET',str(got.exception));self.assertNotIn('DSN',str(got.exception))
        self.assertIsNone(got.exception.__cause__)

    def test_constructor_never_connects_or_reads_keys(self):
        self.assertEqual(0,self.connect_calls);self.assertEqual(0,self.keys.calls)
        self.assertNotIn('hhhh',repr(self.store))

    def test_schema_is_separate_review_material_and_insert_only_uniqueness(self):
        self.assertIn('browser_hash BYTEA UNIQUE',SCHEMA_SQL)
        self.assertIn('clinic_hash BYTEA UNIQUE',SCHEMA_SQL)
        self.assertIn('REFERENCES nexus_operator_v1.principals',SCHEMA_SQL)
        self.assertNotIn('INSERT',SCHEMA_SQL);self.assertEqual(0,self.connect_calls)

    def test_put_intent_real_ciphertext_and_parameterized_insert(self):
        db=self.use([self.clock(),('INSERT INTO nexus_operator_v1.login_intents',None),self.clock()])
        self.store.put_intent(self.intent,NOW)
        sql,params=db.queries[1]
        self.assertNotIn(self.intent.verifier,sql);self.assertNotIn(self.intent.verifier,str(params))
        self.assertNotIn('subject-fixture',str(params))
        self.assertEqual(1,db.commits);self.assertEqual(0,db.rollbacks)
        raw=self.cipher.open('operator-login-intent',self.intent.state_digest,params[4:])
        self.assertIn(self.intent.verifier.encode(),raw)
        self.assertTrue(db.closed)

    def test_take_intent_claim_commits_and_reconstructs(self):
        row=self.intent_row()[:4]
        db=self.use([self.clock(),('UPDATE nexus_operator_v1.login_intents',row),self.clock()])
        got=self.store.take_intent(b's'*32,b'b'*32,b'c'*32,NOW)
        self.assertEqual(self.intent,got);self.assertEqual(1,db.commits)
        sql=db.queries[1][0]
        self.assertIn('browser_hash=%s AND csrf_hash=%s',sql)
        self.assertIn('claimed_at IS NULL AND completed_at IS NULL',sql)

    def test_expired_rightful_state_burns_before_reject(self):
        db=self.use([self.clock(),('UPDATE nexus_operator_v1.login_intents',self.intent_row()[:4]),
                     self.clock(NOW+timedelta(minutes=6))])
        self.denied(lambda:self.store.take_intent(b's'*32,b'b'*32,b'c'*32,NOW))
        self.assertEqual(1,db.commits);self.assertEqual(0,db.rollbacks)

    def test_foreign_or_replayed_state_no_matching_row(self):
        db=self.use([self.clock(),('UPDATE nexus_operator_v1.login_intents',None)])
        self.denied(lambda:self.store.take_intent(b's'*32,b'b'*32,b'c'*32,NOW))
        self.assertEqual(0,db.commits);self.assertEqual(1,db.rollbacks)

    def test_tampered_intent_ciphertext_rejected_after_claim(self):
        row=list(self.intent_row()[:4]);row[3]=bytes(row[3][:-1])+bytes([row[3][-1]^1])
        db=self.use([self.clock(),('UPDATE nexus_operator_v1.login_intents',tuple(row)),self.clock()])
        self.denied(lambda:self.store.take_intent(b's'*32,b'b'*32,b'c'*32,NOW))
        self.assertEqual(1,db.commits)

    def test_bootstrap_session_and_completion_one_transaction(self):
        db=self.use(self.bootstrap_steps())
        result=self.store.commit_login(**self.arguments())
        self.assertEqual(self.record,result);self.assertEqual(1,db.commits)
        self.assertEqual(0,db.rollbacks);self.assertTrue(db.closed)
        queries='\n'.join(sql for sql,_ in db.queries)
        self.assertNotIn('ON CONFLICT',queries);self.assertNotIn('CURRENT_TIMESTAMP',queries)
        for sql,params in db.queries:
            self.assertNotIn('subject-fixture',sql);self.assertNotIn('subject-fixture',str(params))
        session_params=next(params for sql,params in db.queries if 'INSERT INTO nexus_operator_v1.sessions' in sql)
        decoded=self.cipher.open('operator-session',b'x'*32,session_params[3:])
        self.assertNotIn(b'id_token',decoded);self.assertNotIn(b'access_token',decoded)

    def test_deadline_after_intent_lock_rolls_back_before_writes(self):
        db=self.use([('FROM nexus_operator_v1.login_intents',self.intent_row()),self.clock(NOW+timedelta(minutes=6))])
        self.denied(lambda:self.store.commit_login(**self.arguments()))
        self.assertEqual(1,db.rollbacks);self.assertEqual(0,db.commits)
        self.assertFalse(any('INSERT' in sql for sql,_ in db.queries))

    def test_deadline_after_bootstrap_lock_rolls_back(self):
        db=self.use([('FROM nexus_operator_v1.login_intents',self.intent_row()),self.clock(),
            ('FROM nexus_operator_v1.bootstrap',self.approval_row()),self.clock(NOW+timedelta(minutes=11))])
        self.denied(lambda:self.store.commit_login(**self.arguments()))
        self.assertEqual(1,db.rollbacks);self.assertFalse(any('INSERT' in sql for sql,_ in db.queries))

    def test_deadline_before_commit_requests_rollback_not_commit(self):
        db=self.use(self.bootstrap_steps(last_clock=NOW+timedelta(minutes=5)))
        self.denied(lambda:self.store.commit_login(**self.arguments()))
        self.assertEqual(0,db.commits);self.assertEqual(1,db.rollbacks)
        # Only SQL/call ordering proved; fake does not implement durable rollback.
        self.assertTrue(any('INSERT INTO nexus_operator_v1.sessions' in sql for sql,_ in db.queries))

    def test_consumed_or_missing_approval_rejected(self):
        for approval in (None,self.approval_row(consumed=NOW)):
            db=self.use([('FROM nexus_operator_v1.login_intents',self.intent_row()),self.clock(),
                ('FROM nexus_operator_v1.bootstrap',approval),self.clock()])
            self.denied(lambda:self.store.commit_login(**self.arguments()))
            self.assertEqual(1,db.rollbacks);self.assertEqual(0,db.commits)

    def test_bootstrap_uniqueness_error_rolls_back_no_silent_upsert(self):
        steps=self.bootstrap_steps()[:5];steps[-1]=(steps[-1][0],RuntimeError('SECRET uniqueness error'))
        db=self.use(steps);self.denied(lambda:self.store.commit_login(**self.arguments()))
        self.assertEqual(1,db.rollbacks);self.assertEqual(0,db.commits)

    def test_completed_intent_never_commits_again(self):
        row=list(self.intent_row());row[-1]=NOW
        db=self.use([('FROM nexus_operator_v1.login_intents',tuple(row))])
        self.denied(lambda:self.store.commit_login(**self.arguments()))
        self.assertEqual(1,db.rollbacks)

    def test_normal_login_rotates_owned_session_in_same_transaction(self):
        intent=replace(self.intent,bootstrap=None,previous_session_digest=b'o'*32)
        steps=[('FROM nexus_operator_v1.login_intents',self.intent_row(intent)),self.clock(),
            ('FROM nexus_operator_v1.principals',self.principal_row()),self.clock(),
            ('FROM nexus_operator_v1.sessions',self.session_row()),self.clock(),
            ('UPDATE nexus_operator_v1.sessions',None),self.clock(),
            ('INSERT INTO nexus_operator_v1.sessions',None),('UPDATE nexus_operator_v1.login_intents',None),self.clock()]
        db=self.use(steps);result=self.store.commit_login(**self.arguments(intent))
        self.assertEqual(self.record,result);self.assertEqual(1,db.commits)
        self.assertFalse(any('nexus_operator_v1.bootstrap' in sql for sql,_ in db.queries))

    def test_foreign_old_session_rejected_without_revocation(self):
        intent=replace(self.intent,bootstrap=None,previous_session_digest=b'o'*32)
        row=list(self.session_row());row[0]=b'f'*32
        db=self.use([('FROM nexus_operator_v1.login_intents',self.intent_row(intent)),self.clock(),
            ('FROM nexus_operator_v1.principals',self.principal_row()),self.clock(),
            ('FROM nexus_operator_v1.sessions',tuple(row)),self.clock()])
        with self.assertLogs('nexus_adaptacao.google_operator_login_pg', level='WARNING') as captured:
            self.denied(lambda:self.store.commit_login(**self.arguments(intent)))
        self.assertEqual([record.getMessage() for record in captured.records],
                         ['NEXUS_LOGIN previous_session_invalid'])
        self.assertFalse(any('UPDATE nexus_operator_v1.sessions' in sql for sql,_ in db.queries))
        self.assertEqual(1,db.rollbacks)

    def test_normal_login_missing_or_deactivated_principal_rejected(self):
        intent=replace(self.intent,bootstrap=None)
        for row in (None,self.principal_row(active=False)):
            db=self.use([('FROM nexus_operator_v1.login_intents',self.intent_row(intent)),self.clock(),
                ('FROM nexus_operator_v1.principals',row),self.clock()])
            with self.assertLogs('nexus_adaptacao.google_operator_login_pg', level='WARNING') as captured:
                self.denied(lambda:self.store.commit_login(**self.arguments(intent)))
            self.assertEqual([record.getMessage() for record in captured.records],
                             ['NEXUS_LOGIN principal_not_active_or_absent'])
            self.assertEqual(1,db.rollbacks)

    def test_session_lookup_with_current_principal_permission(self):
        digest=b'o'*32
        principal=self.principal|{'google_link_authorized':False}
        row=(*self.session_row(),*self.store._seal('operator-principal',self.subject_hash,principal))
        db=self.use([('JOIN nexus_operator_v1.principals',row),self.clock()])
        result=self.store.load_session_by_digest(digest)
        self.assertFalse(result.google_link_authorized)
        self.assertIn('p.active=TRUE',db.queries[0][0])
        self.assertEqual(1,db.commits)

    def test_revoked_expired_missing_sessions_return_none(self):
        for row,when in ((None,NOW),(self.session_row(revoked=True),NOW),
                         (self.session_row(),self.context.expires_at)):
            self.use([('JOIN nexus_operator_v1.principals',row),self.clock(when)])
            self.assertIsNone(self.store.load_session_by_digest(b'o'*32))

    def test_browser_challenge_consume_is_single_atomic_delete(self):
        db=self.use([('DELETE FROM nexus_operator_v1.browser_starts',(NOW+timedelta(minutes=5),)),self.clock()])
        result=self.store.consume_start(b'a'*32,b'c'*32,NOW)
        self.assertEqual(NOW+timedelta(minutes=5),result.expires_at)
        self.assertIn('cookie_hash=%s AND csrf_hash=%s',db.queries[0][0]);self.assertEqual(1,db.commits)

    def test_expired_browser_challenge_is_deleted_then_rejected(self):
        db=self.use([('DELETE FROM nexus_operator_v1.browser_starts',(NOW,)),self.clock()])
        self.denied(lambda:self.store.consume_start(b'a'*32,b'c'*32,NOW))
        self.assertEqual(1,db.commits)

    def test_callback_cipher_roundtrip_and_expiry(self):
        state=BrowserCallbackState('c'*43,NOW+timedelta(minutes=5));digest=b'b'*32
        db=self.use([self.clock(),('INSERT INTO nexus_operator_v1.browser_callbacks',None),self.clock()])
        self.store.put_callback(digest,state,NOW)
        params=db.queries[1][1];self.assertNotIn(state.csrf_token,str(params))
        row=(state.expires_at,*params[2:])
        self.use([('FROM nexus_operator_v1.browser_callbacks',row),self.clock()])
        self.assertEqual(state,self.store.load_callback(digest,NOW))
        self.use([('FROM nexus_operator_v1.browser_callbacks',row),self.clock(state.expires_at)])
        self.assertIsNone(self.store.load_callback(digest,NOW))

    def test_callback_cipher_wrong_locator_fails_closed(self):
        state=BrowserCallbackState('c'*43,NOW+timedelta(minutes=5))
        row=(state.expires_at,*self.store._seal('operator-browser-callback',b'b'*32,asdict(state)))
        db=self.use([('FROM nexus_operator_v1.browser_callbacks',row),self.clock()])
        self.denied(lambda:self.store.load_callback(b'd'*32,NOW));self.assertEqual(1,db.rollbacks)

    def test_commit_unknown_outcome_is_sanitized_and_not_retried(self):
        db=self.use(self.bootstrap_steps());db.commit_error=True
        self.denied(lambda:self.store.commit_login(**self.arguments()))
        self.assertEqual(1,self.connect_calls);self.assertEqual(1,db.commits);self.assertEqual(1,db.rollbacks)

    def test_autocommit_connection_rejected_without_sql(self):
        db=self.use([]);db.autocommit=True
        self.denied(lambda:self.store.put_start(b'a'*32,b'c'*32,NOW+timedelta(minutes=5),NOW))
        self.assertEqual([],db.queries);self.assertEqual(1,db.rollbacks)

    def test_challenge_put_and_invalid_hash_fail_closed(self):
        db=self.use([self.clock(),('INSERT INTO nexus_operator_v1.browser_starts',None),self.clock()])
        self.store.put_start(b'a'*32,b'c'*32,NOW+timedelta(minutes=5),NOW)
        self.assertEqual(1,db.commits)
        db=self.use([])
        self.denied(lambda:self.store.put_start(b'short',b'c'*32,NOW+timedelta(minutes=5),NOW))
        self.assertEqual([],db.queries)


if __name__=='__main__':unittest.main()
