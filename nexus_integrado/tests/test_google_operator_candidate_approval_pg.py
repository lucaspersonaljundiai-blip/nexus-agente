"""Private approval transaction requests + real AEAD, NOT PostgreSQL locking proof."""
from dataclasses import asdict,replace
from datetime import timedelta
import unittest
from nexus_adaptacao.google_operator_candidate_approval_pg import PrivateCandidateApprovalStore,SCHEMA_SQL
from nexus_adaptacao.google_operator_login import SupervisedFirstAdmin
from nexus_adaptacao.google_operator_login_pg import OperatorStorageRejected
from nexus_adaptacao.google_operator_identification import VerifiedIdentityCandidate
import test_google_operator_identification_pg as fixtures
import test_google_operator_login_pg as login_fixtures
from test_google_operator_login_pg import NOW

class CandidateApprovalTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.IdentificationPGTests();self.f.setUp();self.now=NOW
        original_use=self.f.use
        self.raw_use=original_use
        self.f.use=lambda steps:original_use([('SHOW transaction_isolation',('read committed',))]+steps)
        self.store=PrivateCandidateApprovalStore(administrative_store=self.f.store,clock=lambda:self.now)
        self.approval=SupervisedFirstAdmin('approval-fixture','subject-fixture','operator-fixture',
            'clinic-fixture','calendar-fixture',NOW+timedelta(minutes=4))
        self.candidate=VerifiedIdentityCandidate(self.f.a.reference,b'a'*32,'https://accounts.google.com',
            self.approval.expected_subject,NOW,self.f.a.expires_at)
    def row(self,candidate=None):
        c=candidate or self.candidate
        return (self.f.crypto._index('identification-supervisor',[c.supervision_reference]),c.verified_at,c.expires_at,
            *self.f.crypto._seal('identification-candidate',b'a'*32,asdict(c)))
    def steps(self,*,row=None,challenge=None,final=NOW,replay=None):
        return [self.f.select(challenge),('FROM nexus_identification_v1.candidates',row or self.row()),self.f.clock(),
            ('SELECT approval_hash FROM nexus_identification_v1.candidate_approvals',replay),
            ('INSERT INTO nexus_operator_v1.bootstrap',None),
            ('INSERT INTO nexus_identification_v1.candidate_approvals',None),self.f.clock(final)]
    def promote(self,**changes):
        args=dict(challenge_digest=b'a'*32,browser_digest=b'b'*32,
            supervisor_reference=self.f.a.reference,approval=self.approval)
        args.update(changes);return self.store.promote(**args)
    def deny(self,call=None):
        with self.assertRaises(OperatorStorageRejected) as got:(call or self.promote)()
        self.assertNotIn('SECRET',str(got.exception));self.assertNotIn('subject-fixture',str(got.exception))
        self.assertIsNone(got.exception.__cause__)
    def test_construction_and_invalid_input_no_io(self):
        self.assertEqual(0,self.f.calls)
        for args in ({'approval':None},{'challenge_digest':b'a'},{'approval':replace(self.approval,expires_at=NOW)}):
            self.deny(lambda:self.promote(**args))
        self.assertEqual(0,self.f.calls);self.assertNotIn(self.f.a.reference,repr(self.store))
    def test_promotion_encrypts_exact_bootstrap_and_atomic_consumption(self):
        db=self.f.use(self.steps());self.assertTrue(self.promote());self.assertEqual(1,db.commits)
        params=db.queries[5][1];data=self.f.crypto._open('operator-bootstrap',params[0],params[2:])
        self.assertEqual(asdict(self.approval)|{'expires_at':self.approval.expires_at.isoformat()},data)
        self.assertNotIn(self.approval.expected_subject,repr(params));self.assertEqual(0,db.rollbacks)
        self.assertEqual(params[0],db.queries[6][1][2]);self.assertIn('FOR UPDATE OF s,c',db.queries[1][0])
        self.assertFalse(any('principals' in q or 'sessions' in q for q,_ in db.queries))
    def test_subject_reference_and_cross_challenge_rejected(self):
        candidates=(replace(self.candidate,subject='other'),replace(self.candidate,supervision_reference='other'),
            replace(self.candidate,challenge_digest=b'z'*32),replace(self.candidate,issuer='evil'))
        for c in candidates:
            db=self.f.use(self.steps(row=self.row(c))[:3]);self.deny();self.assertEqual(0,db.commits)
        db=self.f.use(self.steps()[:3]);self.deny(lambda:self.promote(supervisor_reference='other'))
        self.assertEqual(0,db.commits)
    def test_inactive_revoked_unclaimed_supervision_denies(self):
        for row in (self.f.challenge_row(active=False),self.f.challenge_row(revoked=True),self.f.challenge_row(claimed=None)):
            db=self.f.use(self.steps(challenge=row)[:3]);self.deny();self.assertEqual(0,db.commits)
    def test_foreign_browser_denied_before_candidate_read(self):
        db=self.f.use([self.f.select()]);self.deny(lambda:self.promote(browser_digest=b'z'*32))
        self.assertEqual(2,len(db.queries));self.assertEqual(0,db.commits)
    def test_replay_and_simulated_unique_race_never_reissue(self):
        db=self.f.use(self.steps(replay=(b'x'*32,))[:4]);self.deny();self.assertEqual(0,db.commits)
        steps=self.steps()[:6];steps[-1]=(steps[-1][0],RuntimeError('SECRET unique conflict'))
        db=self.f.use(steps);self.deny();self.assertEqual(0,db.commits);self.assertEqual(1,db.rollbacks)
        self.assertTrue(any('INSERT INTO nexus_operator_v1.bootstrap' in q for q,_ in db.queries))
    def test_after_lock_expiry_and_no_ttl_extension(self):
        steps=self.steps()[:3];steps[2]=self.f.clock(self.approval.expires_at)
        db=self.f.use(steps);self.deny();self.assertEqual(0,db.commits)
        db=self.f.use(self.steps()[:3]);self.deny(lambda:self.promote(approval=replace(self.approval,expires_at=self.f.a.expires_at+timedelta(seconds=1))))
        self.assertEqual(0,db.commits)
    def test_final_clock_after_both_inserts_rolls_back(self):
        for time in (self.approval.expires_at,NOW-timedelta(seconds=1)):
            db=self.f.use(self.steps(final=time));self.deny();self.assertEqual(0,db.commits)
            self.assertEqual(2,sum(q.startswith('INSERT ') for q,_ in db.queries));self.assertEqual(1,db.rollbacks)
    def test_each_sql_failure_rolls_back_and_redacts(self):
        for index in range(7):
            steps=self.steps()[:index+1];steps[index]=(steps[index][0],RuntimeError('SECRET DSN'))
            db=self.f.use(steps);self.deny();self.assertEqual(0,db.commits);self.assertEqual(1,db.rollbacks)
    def test_ciphertext_corruption_rejected(self):
        row=list(self.row());row[-1]=row[-1][:-1]+bytes([row[-1][-1]^1])
        db=self.f.use(self.steps(row=tuple(row))[:3]);self.deny();self.assertEqual(0,db.commits)
    def test_uncertain_and_late_commit_no_retry(self):
        db=self.f.use(self.steps());db.commit_error=True;self.deny();self.assertEqual(1,self.f.calls);self.assertEqual(1,db.commits)
        db=self.f.use(self.steps());commit=db.commit
        def late():commit();self.now=self.approval.expires_at
        db.commit=late;self.deny();self.assertEqual(2,self.f.calls);self.assertEqual(1,db.commits)
    def revoke_steps(self,final=NOW):
        return [('SELECT active FROM nexus_identification_v1.supervisors',(True,)),self.f.clock(),
            ('UPDATE nexus_identification_v1.supervisors',None),('UPDATE nexus_identification_v1.challenges',None),
            ('UPDATE nexus_operator_v1.bootstrap b',None),('UPDATE nexus_identification_v1.candidate_approvals',None),self.f.clock(final)]
    def revoke(self):return self.store.revoke_supervisor(supervisor_reference=self.f.a.reference)
    def test_revoke_atomically_invalidates_only_pending_bootstraps(self):
        db=self.f.use(self.revoke_steps());self.assertTrue(self.revoke());self.assertEqual(1,db.commits)
        sql=db.queries[5][0];self.assertIn('b.consumed_at IS NULL',sql);self.assertIn('a.supervisor_hash=%s',sql)
        self.assertIn('FOR UPDATE',db.queries[1][0]);self.assertNotIn('principals',repr(db.queries))
        self.assertNotIn('DELETE',repr(db.queries));self.assertNotIn('sessions',repr(db.queries))
    def test_revoke_failure_rolls_back_and_unknown_commit_not_retried(self):
        for i in range(7):
            steps=self.revoke_steps()[:i+1];steps[i]=(steps[i][0],RuntimeError('SECRET'))
            db=self.f.use(steps);self.deny(self.revoke);self.assertEqual(0,db.commits);self.assertEqual(1,db.rollbacks)
        before=self.f.calls;db=self.f.use(self.revoke_steps());db.commit_error=True
        self.deny(self.revoke);self.assertEqual(before+1,self.f.calls);self.assertEqual(1,db.commits)
    def test_unknown_supervisor_and_clock_regression_deny(self):
        db=self.f.use([('SELECT active FROM nexus_identification_v1.supervisors',None)])
        self.deny(self.revoke);self.assertEqual(0,db.commits)
        db=self.f.use(self.revoke_steps(final=NOW-timedelta(seconds=1)))
        self.deny(self.revoke);self.assertEqual(0,db.commits)
    def test_bootstrap_wire_contract_accepted_by_existing_commit_login(self):
        db=self.f.use(self.steps());self.promote();params=db.queries[5][1]
        l=login_fixtures.OperatorPGTests();l.setUp();l.approval=self.approval
        l.intent=replace(l.intent,bootstrap=self.approval,expires_at=self.approval.expires_at)
        steps=l.bootstrap_steps();steps[2]=(steps[2][0],(params[1],None,*params[2:]))
        login_db=l.use(steps);result=l.store.commit_login(**(l.arguments()|{'deadline':self.approval.expires_at}))
        self.assertEqual(self.approval.expected_subject,result.context.expected_google_account)
        self.assertEqual(1,login_db.commits)
        steps=l.bootstrap_steps()[:4];steps[2]=(steps[2][0],(params[1],NOW,*params[2:]))
        login_db=l.use(steps);self.deny(lambda:l.store.commit_login(**(l.arguments()|{'deadline':self.approval.expires_at})))
        self.assertEqual(0,login_db.commits)
    def test_actual_isolation_rejected_before_authority_reads_or_writes(self):
        for isolation in ('repeatable read','serializable','read uncommitted',None):
            for call in (self.promote,self.revoke):
                db=self.raw_use([('SHOW transaction_isolation',(isolation,))])
                self.deny(call);self.assertEqual(1,len(db.queries));self.assertEqual(0,db.commits)
                self.assertEqual(1,db.rollbacks)
    def test_schema_review_only_unique_mapping_no_runtime_grants(self):
        self.assertIn('challenge_hash BYTEA PRIMARY KEY',SCHEMA_SQL);self.assertIn('approval_hash BYTEA UNIQUE NOT NULL',SCHEMA_SQL)
        for forbidden in ('GRANT ','CREATE ROLE','ALTER TABLE','principals','sessions'):
            self.assertNotIn(forbidden,SCHEMA_SQL)


class PrivateBootstrapLoaderTests(unittest.TestCase):
    def setUp(self):
        self.t=CandidateApprovalTests();self.t.setUp()
        self.f,self.store,self.approval=self.t.f,self.t.store,self.t.approval
    def row(self,approval=None):
        a=approval or self.approval
        locator=self.f.crypto._index('approval',[self.approval.approval_id])
        return (None,NOW,self.f.a.expires_at,a.expires_at,None,
                *self.f.crypto._seal('operator-bootstrap',locator,asdict(a)))
    def steps(self,row=None,challenge=None,final=NOW):
        return [self.f.select(challenge),self.f.clock(),
            ('FROM nexus_identification_v1.candidate_approvals a',self.row() if row is None else row),
            self.f.clock(final)]
    def load(self,**changes):
        args=dict(approval_id=self.approval.approval_id,challenge_digest=b'a'*32,
                  browser_digest=b'b'*32,supervisor_reference=self.f.a.reference)
        return self.store.load_bootstrap(**(args|changes))
    def deny(self,call=None):self.t.deny(call or self.load)
    def test_read_only_reconstruction_and_exact_binding(self):
        db=self.f.use(self.steps());loaded=self.load()
        self.assertEqual(self.approval,loaded);self.assertIsNot(self.approval,loaded)
        self.assertEqual(1,db.commits)
        self.assertTrue(all(q.startswith(('SHOW ','SELECT ')) for q,_ in db.queries))
        sql,args=db.queries[3]
        self.assertIn('FOR UPDATE OF b',sql)
        self.assertIn('c.supervisor_hash=a.supervisor_hash',sql)
        self.assertEqual((b'a'*32,self.f.crypto._index('identification-supervisor',[self.f.a.reference]),
            self.f.crypto._index('approval',[self.approval.approval_id])),args)
        self.assertNotIn(self.approval.expected_subject,repr(db.queries))
    def test_all_existing_approval_id_shapes_roundtrip(self):
        for reference in ('a'*129,'approval with space','a'*512):
            self.approval=replace(self.approval,approval_id=reference)
            self.t.approval=self.approval
            self.t.candidate=replace(self.t.candidate,subject=self.approval.expected_subject)
            db=self.f.use(self.t.steps());self.assertTrue(self.t.promote())
            self.assertEqual(1,db.commits)
            db=self.f.use(self.steps());self.assertEqual(self.approval,self.load())
            self.assertEqual(1,db.commits)

    def test_invalid_references_no_connection_and_wrong_browser_no_read(self):
        for change in ({'approval_id':''},{'approval_id':'SECRET\n'},
                       {'supervisor_reference':None},{'challenge_digest':bytearray(b'a'*32)}):
            self.deny(lambda:self.load(**change))
        self.assertEqual(0,self.f.calls)
        db=self.f.use([self.f.select()]);self.deny(lambda:self.load(browser_digest=b'z'*32))
        self.assertEqual(2,len(db.queries));self.assertEqual(0,db.commits)
    def test_current_revocation_and_pending_binding_fail_closed(self):
        for challenge in (self.f.challenge_row(active=False),self.f.challenge_row(revoked=True),
                          self.f.challenge_row(claimed=None)):
            db=self.f.use(self.steps(challenge=challenge)[:2]);self.deny();self.assertEqual(0,db.commits)
        for index,value in ((0,NOW),(4,NOW),(1,NOW+timedelta(seconds=1)),
                            (2,NOW),(3,NOW)):
            row=list(self.row());row[index]=value
            db=self.f.use(self.steps(row=tuple(row))[:3]);self.deny();self.assertEqual(0,db.commits)
        db=self.f.use(self.steps()[:2]+[('FROM nexus_identification_v1.candidate_approvals a',None)])
        self.deny();self.assertEqual(0,db.commits)
        db=self.f.use(self.steps()[:2]);self.deny(lambda:self.load(supervisor_reference='other'))
    def test_cipher_identity_tampering_and_isolation_reject(self):
        row=list(self.row());row[-1]=row[-1][:-1]+bytes([row[-1][-1]^1])
        for bad in (tuple(row),self.row(replace(self.approval,approval_id='other'))):
            db=self.f.use(self.steps(row=bad)[:3]);self.deny();self.assertEqual(0,db.commits)
        for isolation in ('repeatable read','serializable'):
            db=self.t.raw_use([('SHOW transaction_isolation',(isolation,))]);self.deny()
            self.assertEqual(1,len(db.queries))
    def test_fresh_clock_after_locks_and_late_ack_no_retry(self):
        for clock in (self.approval.expires_at,NOW-timedelta(seconds=1)):
            db=self.f.use(self.steps(final=clock));self.deny();self.assertEqual(0,db.commits)
        db=self.f.use(self.steps());original=db.commit
        def late():original();self.t.now=self.approval.expires_at
        db.commit=late;self.deny();self.assertEqual(1,db.commits)
        self.assertEqual(3,self.f.calls)
    def test_sql_or_commit_failure_never_returns_or_retries(self):
        for i in range(4):
            steps=self.steps()[:i+1];steps[i]=(steps[i][0],RuntimeError('SECRET database'))
            db=self.f.use(steps);self.deny();self.assertEqual(0,db.commits)
        before=self.f.calls;db=self.f.use(self.steps());db.commit_error=True;self.deny()
        self.assertEqual(before+1,self.f.calls);self.assertEqual(1,db.commits)
    def test_loaded_object_is_not_authority_at_login_commit(self):
        self.f.use(self.steps());loaded=self.load()
        l=login_fixtures.OperatorPGTests();l.setUp();l.approval=loaded
        l.intent=replace(l.intent,bootstrap=loaded,expires_at=loaded.expires_at)
        # Positive control: existing commit accepts the same stored wire contract.
        db=l.use(l.bootstrap_steps())
        result=l.store.commit_login(**(l.arguments()|{'deadline':loaded.expires_at}))
        self.assertEqual(loaded.expected_subject,result.context.expected_google_account)
        self.assertEqual(1,db.commits)
        # Both competing consumption and supervisor revocation mark consumed_at.
        for reason in ('consumed','revoked'):
            with self.subTest(reason=reason):
                steps=l.bootstrap_steps()[:4];row=list(steps[2][1]);row[1]=NOW
                steps[2]=(steps[2][0],tuple(row));db=l.use(steps)
                self.deny(lambda:l.store.commit_login(**(l.arguments()|{'deadline':loaded.expires_at})))
                self.assertEqual(0,db.commits)
                self.assertFalse(any(q.startswith('INSERT ') for q,_ in db.queries))
        steps=l.bootstrap_steps()[:2];steps[1]=l.clock(loaded.expires_at)
        db=l.use(steps)
        self.deny(lambda:l.store.commit_login(**(l.arguments()|{'deadline':loaded.expires_at})))
        self.assertEqual(2,len(db.queries))
        self.assertIn('FROM nexus_operator_v1.login_intents',db.queries[0][0])
        self.assertEqual('SELECT clock_timestamp()',db.queries[1][0])
        self.assertEqual(0,db.commits)
        self.assertFalse(any(q.startswith('INSERT ') for q,_ in db.queries))

if __name__=='__main__':unittest.main()
