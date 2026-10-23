"""Scripted DBAPI + real AEAD checks, NOT PostgreSQL execution/locking proof."""
from dataclasses import asdict,replace
from datetime import timedelta
import unittest
from unittest.mock import patch
from nexus_adaptacao.google_operator_identification_pg import PostgresOperatorIdentificationStore,SCHEMA_SQL
from nexus_adaptacao.google_operator_identification import SupervisorChallenge,IdentificationIntent
from nexus_adaptacao.google_operator_login import LoginIntent
from nexus_adaptacao.google_operator_login_pg import OperatorStorageRejected
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from test_google_operator_login_pg import Keys,ScriptDB,NOW

class IdentificationPGTests(unittest.TestCase):
    def setUp(self):
        self.calls=0;self.db=None
        def connect():self.calls+=1;return self.db
        self.store=PostgresOperatorIdentificationStore(connect,EnvelopeCipher(Keys()),index_key=b'h'*32)
        self.crypto=self.store._storage
        self.a=SupervisorChallenge('private-supervisor-reference',b'a'*32,b'b'*32,NOW,NOW+timedelta(minutes=5))
        self.intent=LoginIntent(b's'*32,b'p'*32,b'c'*32,'n'*43,'v'*43,'fixture-client',
            'https://fixture.invalid/operator/identify/callback',NOW,self.a.expires_at,None,None)
        self.record=IdentificationIntent(self.intent,self.a)
    def clock(self,when=NOW):return ('SELECT clock_timestamp()',(when,))
    def challenge_row(self,*,claimed=NOW,revoked=False,active=True,a=None):
        a=a or self.a
        return (a.browser_digest,a.expires_at,revoked,claimed,
            *self.crypto._seal('identification-supervisor',a.challenge_digest,asdict(a)),active,
            self.crypto._index('identification-supervisor',[a.reference]))
    def intent_row(self,record=None):
        r=record or self.record
        return (min(r.login.expires_at,r.supervision.expires_at),
            *self.crypto._seal('identification-intent',r.login.state_digest,asdict(r)))
    def use(self,steps):self.db=ScriptDB(steps);return self.db
    def select(self,row=None):return ('FROM nexus_identification_v1.challenges',row or self.challenge_row())
    def take_steps(self,*,row=None,intent_row=None,last_clock=NOW):
        return [self.select(row),self.clock(),('UPDATE nexus_identification_v1.intents',intent_row or self.intent_row()),self.clock(last_clock)]
    def claim(self):return self.store.claim_supervisor(b'a'*32,b'b'*32,NOW)
    def take(self,**changes):
        args=dict(state=b's'*32,preauth=b'p'*32,csrf=b'c'*32,challenge=b'a'*32,browser=b'b'*32,now=NOW)
        args.update(changes);return self.store.take_identification(**args)
    def deny(self,call):
        with self.assertRaises(OperatorStorageRejected) as got:call()
        self.assertNotIn('SECRET',str(got.exception));self.assertNotIn('DSN',str(got.exception))
    def test_constructor_no_connection_and_no_grant_api(self):
        self.assertEqual(0,self.calls)
        for method in ('commit_login','provision','grant','issue_session'):
            self.assertFalse(hasattr(self.store,method))
        self.assertNotIn('private-supervisor',repr(self.store))
    def test_claim_locks_current_supervisor_and_consumes_once(self):
        db=self.use([self.select(self.challenge_row(claimed=None)),self.clock(),
            ('UPDATE nexus_identification_v1.challenges',(b'a'*32,)),self.clock()])
        self.assertEqual(self.a,self.claim());self.assertEqual(1,db.commits)
        self.assertIn('FOR UPDATE OF s,c',db.queries[0][0])
    def test_claim_rejects_revoked_inactive_or_used(self):
        for row in (self.challenge_row(claimed=None,revoked=True),self.challenge_row(claimed=None,active=False),self.challenge_row()):
            db=self.use([self.select(row),self.clock()]);self.deny(self.claim)
            self.assertEqual(0,db.commits);self.assertEqual(1,db.rollbacks)
            self.assertFalse(any(q.startswith('UPDATE ') for q,_ in db.queries))
    def test_claim_fresh_clock_after_lock_deadline(self):
        db=self.use([self.select(self.challenge_row(claimed=None)),self.clock(self.a.expires_at)])
        self.deny(self.claim);self.assertEqual(0,db.commits)
    def test_foreign_browser_never_burns_challenge(self):
        db=self.use([self.select()]);self.deny(lambda:self.store.claim_supervisor(b'a'*32,b'z'*32,NOW))
        self.assertEqual(1,len(db.queries));self.assertEqual(0,db.commits)
    def test_put_encrypts_nonce_pkce_and_rechecks_supervisor(self):
        db=self.use([self.select(),self.clock(),('INSERT INTO nexus_identification_v1.intents',None),self.clock()])
        self.store.put_identification(self.record,NOW)
        params=db.queries[2][1]
        self.assertNotIn('v'*43,repr(params));self.assertNotIn('n'*43,repr(params))
        data=self.crypto._open('identification-intent',b's'*32,params[5:])
        self.assertEqual('v'*43,data['login']['verifier']);self.assertEqual(1,db.commits)
    def test_put_revoked_after_begin_has_no_insert(self):
        db=self.use([self.select(self.challenge_row(revoked=True)),self.clock()])
        self.deny(lambda:self.store.put_identification(self.record,NOW));self.assertEqual(0,db.commits)
        self.assertFalse(any('INSERT' in q for q,_ in db.queries))
    def test_put_final_deadline_rolls_back(self):
        db=self.use([self.select(),self.clock(),('INSERT INTO nexus_identification_v1.intents',None),self.clock(self.a.expires_at)])
        self.deny(lambda:self.store.put_identification(self.record,NOW));self.assertEqual(0,db.commits);self.assertEqual(1,db.rollbacks)
    def test_take_reads_current_supervisor_returns_exact_intent(self):
        db=self.use(self.take_steps());self.assertEqual(self.record,self.take());self.assertEqual(1,db.commits)
        query=db.queries[2][0]
        for predicate in ('challenge_hash=%s','preauth_hash=%s','csrf_hash=%s','claimed_at IS NULL'):self.assertIn(predicate,query)
    def test_revocation_after_begin_burns_callback_without_identity(self):
        for row in (self.challenge_row(revoked=True),self.challenge_row(active=False)):
            db=self.use(self.take_steps(row=row));self.deny(self.take)
            self.assertEqual(1,db.commits);self.assertEqual(0,db.rollbacks)
    def test_take_expired_after_lock_burns_before_reject(self):
        db=self.use(self.take_steps(last_clock=self.a.expires_at));self.deny(self.take)
        self.assertEqual(1,db.commits)
    def test_wrong_csrf_or_replay_matching_update_returns_no_row(self):
        db=self.use([self.select(),self.clock(),('UPDATE nexus_identification_v1.intents',None)])
        self.deny(self.take);self.assertEqual(0,db.commits);self.assertEqual(1,db.rollbacks)
    def test_cipher_tampering_rejected_after_consumption(self):
        row=list(self.intent_row());row[-1]=bytes(row[-1])[:-1]+bytes([bytes(row[-1])[-1]^1])
        db=self.use(self.take_steps(intent_row=tuple(row)));self.deny(self.take);self.assertEqual(1,db.commits)
    def test_cross_context_ciphertext_never_decodes(self):
        row=(self.a.expires_at,*self.crypto._seal('operator-login-intent',b's'*32,asdict(self.record)))
        db=self.use(self.take_steps(intent_row=row));self.deny(self.take);self.assertEqual(1,db.commits)
    def test_uncertain_commit_rejected_without_retry(self):
        db=self.use(self.take_steps());db.commit_error=True
        self.deny(self.take);self.assertEqual(1,self.calls);self.assertEqual(1,db.commits);self.assertEqual(1,db.rollbacks)
    def test_autocommit_connection_rejected_before_query(self):
        db=self.use([]);db.autocommit=True;self.deny(self.take);self.assertEqual([],db.queries)
    def test_clock_regression_after_claim_mutation_rolls_back(self):
        db=self.use(self.take_steps(last_clock=NOW-timedelta(seconds=1)));self.deny(self.take)
        self.assertEqual(0,db.commits);self.assertEqual(1,db.rollbacks)
    def test_schema_only_isolated_tables_and_one_intent_per_challenge(self):
        self.assertIn('challenge_hash BYTEA UNIQUE NOT NULL',SCHEMA_SQL)
        self.assertIn('REFERENCES nexus_identification_v1.supervisors',SCHEMA_SQL)
        self.assertIn('lock_marker BOOLEAN NOT NULL DEFAULT FALSE CHECK(lock_marker=FALSE)',SCHEMA_SQL)
        self.assertNotIn('nexus_operator_v1.',SCHEMA_SQL)
        self.assertNotIn('GRANT ',SCHEMA_SQL);self.assertNotIn('DROP ',SCHEMA_SQL)

if __name__=='__main__':unittest.main()
