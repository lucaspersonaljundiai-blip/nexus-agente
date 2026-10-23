"""Scripted DBAPI and real AEAD only; no SQL engine or durable locking proof."""
from dataclasses import replace
from datetime import timedelta
import unittest
from nexus_adaptacao.google_operator_candidate_pg import PostgresIdentificationCandidateIntake, SCHEMA_SQL
from nexus_adaptacao.google_operator_identification import VerifiedIdentityCandidate
from nexus_adaptacao.google_operator_login_pg import OperatorStorageRejected
import test_google_operator_identification_pg as fixtures
from test_google_operator_login_pg import NOW

class CandidateIntakeTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.IdentificationPGTests();self.f.setUp();self.now=NOW
        self.sink=PostgresIdentificationCandidateIntake(identification_store=self.f.store,
            challenge_digest=b'a'*32,browser_digest=b'b'*32,clock=lambda:self.now)
        self.candidate=VerifiedIdentityCandidate(self.f.a.reference,b'a'*32,'https://accounts.google.com',
            'fixture-subject',NOW,NOW+timedelta(minutes=5))
    def steps(self,*,row=None,claimed=NOW,final=NOW):
        return [self.f.select(row),('FROM nexus_identification_v1.intents',(self.f.a.expires_at,claimed)),
            self.f.clock(),('INSERT INTO nexus_identification_v1.candidates',None),self.f.clock(final)]
    def denied(self,candidate=None):
        with self.assertRaises(OperatorStorageRejected) as got:self.sink(candidate or self.candidate)
        self.assertNotIn('fixture-subject',str(got.exception));self.assertNotIn('SECRET',str(got.exception))
    def test_no_constructor_io_or_authorization_api(self):
        self.assertEqual(0,self.f.calls)
        for name in ('approve','grant','commit_login','read_candidate','issue_challenge'):
            self.assertFalse(hasattr(self.sink,name))
        self.assertNotIn(self.f.a.reference,repr(self.sink))
    def test_private_candidate_ciphertext_only_insert_and_commit(self):
        db=self.f.use(self.steps());self.assertIs(True,self.sink(self.candidate));self.assertEqual(1,db.commits)
        query,params=db.queries[3];self.assertNotIn('fixture-subject',repr(params))
        data=self.f.crypto._open('identification-candidate',b'a'*32,params[4:])
        self.assertEqual('fixture-subject',data['subject']);self.assertFalse(data['administrator_authorized'])
        self.assertNotIn('ON CONFLICT',query);self.assertIn('FOR UPDATE',db.queries[1][0])
    def test_revocation_and_inactive_supervisor_rechecked(self):
        for row in (self.f.challenge_row(revoked=True),self.f.challenge_row(active=False),self.f.challenge_row(claimed=None)):
            db=self.f.use(self.steps(row=row)[:3]);self.denied()
            self.assertEqual(0,db.commits);self.assertFalse(any('INSERT' in q for q,_ in db.queries))
    def test_unconsumed_intent_cannot_accept_candidate(self):
        db=self.f.use(self.steps(claimed=None)[:2]);self.denied();self.assertEqual(0,db.commits)
    def test_wrong_supervision_reference_rejected(self):
        db=self.f.use(self.steps()[:3]);self.denied(replace(self.candidate,supervision_reference='foreign'))
        self.assertEqual(0,db.commits)
    def test_wrong_bound_browser_rejected(self):
        self.sink._browser=b'z'*32;db=self.f.use([self.f.select()]);self.denied();self.assertEqual(0,db.commits)
    def test_invalid_candidate_no_connection(self):
        for candidate in (replace(self.candidate,subject=''),replace(self.candidate,subject='a\n'),
                          replace(self.candidate,issuer='evil'),replace(self.candidate,expires_at=NOW),
                          replace(self.candidate,verified_at=NOW+timedelta(seconds=1)),
                          replace(self.candidate,expires_at=NOW+timedelta(seconds=301))):
            self.denied(candidate)
        self.assertEqual(0,self.f.calls)
    def test_expiry_after_lock_prevents_insert(self):
        steps=self.steps()[:3];steps[2]=self.f.clock(self.f.a.expires_at)
        db=self.f.use(steps);self.denied();self.assertEqual(0,db.commits)
    def test_final_clock_expiry_rolls_back_after_insert(self):
        db=self.f.use(self.steps(final=self.f.a.expires_at));self.denied()
        self.assertTrue(any('INSERT' in q for q,_ in db.queries));self.assertEqual(1,db.rollbacks);self.assertEqual(0,db.commits)
    def test_clock_regression_rolls_back(self):
        db=self.f.use(self.steps(final=NOW-timedelta(seconds=1)));self.denied();self.assertEqual(0,db.commits)
    def test_uncertain_commit_no_retry(self):
        db=self.f.use(self.steps());db.commit_error=True;self.denied()
        self.assertEqual(1,self.f.calls);self.assertEqual(1,db.commits)
    def test_late_ack_rejects_without_claiming_rollback(self):
        db=self.f.use(self.steps());original=db.commit
        def late():original();self.now+=timedelta(minutes=6)
        db.commit=late;self.denied();self.assertEqual(1,db.commits);self.assertEqual(0,db.rollbacks)
    def test_same_supervisor_different_challenge_candidate_rejected_before_db(self):
        crossed=replace(self.candidate,challenge_digest=b'z'*32)
        self.assertEqual(self.candidate.supervision_reference,crossed.supervision_reference)
        self.denied(crossed);self.assertEqual(0,self.f.calls)
    def test_duplicate_candidate_insert_failure_not_upserted(self):
        steps=self.steps()[:4];steps[3]=('INSERT INTO nexus_identification_v1.candidates',ValueError('synthetic unique violation SECRET'))
        db=self.f.use(steps);self.denied();self.assertEqual(0,db.commits);self.assertEqual(1,self.f.calls)
    def test_concurrent_intake_simulated_unique_constraint_only_one_success(self):
        # This synchronization is a fixture, NOT PostgreSQL locks/uniqueness proof.
        from concurrent.futures import ThreadPoolExecutor
        from threading import Lock, Barrier
        from test_google_operator_login_pg import ScriptDB
        lock=Lock();inserted=set();barrier=Barrier(2);databases=[]
        class UniqueFixtureDB(ScriptDB):
            def execute(inner,sql,params=()):
                if sql.startswith('INSERT INTO nexus_identification_v1.candidates'):
                    with lock:
                        if params[0] in inserted:raise ValueError('synthetic duplicate')
                        inserted.add(params[0])
                return super().execute(sql,params)
        def connect():
            db=UniqueFixtureDB(self.steps())
            with lock:databases.append(db)
            barrier.wait(timeout=2);return db
        self.f.crypto._connect=connect
        def attempt(_):
            try:return self.sink(self.candidate)
            except OperatorStorageRejected:return False
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(attempt,range(2)))
        self.assertEqual(1,sum(results));self.assertEqual(1,sum(db.commits for db in databases))

    def test_schema_one_intake_per_challenge_no_authority_columns(self):
        self.assertIn('challenge_hash BYTEA PRIMARY KEY REFERENCES',SCHEMA_SQL)
        self.assertIn('REFERENCES nexus_identification_v1.supervisors',SCHEMA_SQL)
        self.assertNotIn('approved',SCHEMA_SQL);self.assertNotIn('principal',SCHEMA_SQL)

if __name__=='__main__':unittest.main()
