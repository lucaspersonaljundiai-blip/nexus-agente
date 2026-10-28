"""Private command offline contracts; scripted DBAPI, NOT SQL/ACL/PG proof."""
from dataclasses import asdict,replace
from datetime import timedelta
import io
import unittest
from unittest.mock import patch
from nexus_adaptacao.google_operator_ceremony import pairing_context
from nexus_adaptacao.google_operator_ceremony_admin import PrivateCeremonyOperator,AUTHORIZE,REVIEW,APPROVE,main
from nexus_adaptacao.google_operator_identification import SupervisorChallenge,VerifiedIdentityCandidate
from nexus_adaptacao.google_operator_login_pg import OperatorStorageRejected
import test_google_operator_identification_pg as fixtures
from test_google_operator_login_pg import NOW,ScriptDB

class CeremonyAdminTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.IdentificationPGTests();self.f.setUp();self.now=NOW
        self.pair=(b'b'*32).hex()
        _,self.challenge,self.browser,self.reference,self.approval_id=pairing_context(b'h'*32,self.pair)
        self.f.a=SupervisorChallenge(self.reference,self.challenge,self.browser,NOW,NOW+timedelta(minutes=5))
        self.candidate=VerifiedIdentityCandidate(self.reference,self.challenge,'https://accounts.google.com',
            'verified-subject-fixture',NOW,self.f.a.expires_at)
        self.operator=PrivateCeremonyOperator(administrative_store=self.f.store,clock=lambda:self.now)
    def use(self,steps):return self.f.use([('SHOW transaction_isolation',('read committed',))]+steps)
    def candidate_row(self,c=None):
        c=c or self.candidate
        return (self.f.crypto._index('identification-supervisor',[c.supervision_reference]),c.verified_at,c.expires_at,
            *self.f.crypto._seal('identification-candidate',self.challenge,asdict(c)))
    def review_steps(self,row=None,challenge=None,final=NOW):
        return [self.f.select(challenge),self.f.clock(),
            ('FROM nexus_identification_v1.candidates',row or self.candidate_row()),self.f.clock(final)]
    def authorize_steps(self,final=NOW):
        return [self.f.clock(),('INSERT INTO nexus_identification_v1.supervisors',None),
            ('INSERT INTO nexus_identification_v1.challenges',None),self.f.clock(final)]
    def denied(self,call):
        with self.assertRaises(OperatorStorageRejected) as got:call()
        for fragment in ('SECRET','verified-subject-fixture',self.pair):self.assertNotIn(fragment,str(got.exception))
    def test_confirmation_and_input_never_establish_authority_or_io(self):
        self.denied(lambda:self.operator.authorize(self.pair,confirmation='yes'))
        self.denied(lambda:self.operator.review(self.pair,confirmation='yes'))
        self.denied(lambda:self.operator.approve(self.pair,expected_subject='x',operator_id='o',clinic_id='c',calendar_id='a',confirmation='yes'))
        self.denied(lambda:self.operator.authorize('not-a-pair',confirmation=AUTHORIZE))
        self.assertEqual(0,self.f.calls)
    def test_authorize_exact_bound_short_challenge_no_principal_or_ddl(self):
        db=self.use(self.authorize_steps());self.assertTrue(self.operator.authorize(self.pair,confirmation=AUTHORIZE))
        self.assertEqual(1,db.commits)
        sql,args=db.queries[3]
        self.assertEqual((self.challenge,self.f.crypto._index('identification-supervisor',[self.reference]),self.browser,self.f.a.expires_at),args[:4])
        data=self.f.crypto._open('identification-supervisor',self.challenge,args[4:])
        self.assertEqual(self.reference,data['reference']);self.assertEqual(self.browser.hex(),data['browser_digest'])
        for forbidden in ('CREATE ','GRANT ','UPDATE ','ON CONFLICT','principals','bootstrap','sessions'):
            self.assertNotIn(forbidden,repr(db.queries))
    def test_authorize_replay_or_final_failure_never_overwrites_or_retries(self):
        for index in (1,2):
            steps=self.authorize_steps()[:index+1];steps[index]=(steps[index][0],RuntimeError('SECRET duplicate'))
            db=self.use(steps);self.denied(lambda:self.operator.authorize(self.pair,confirmation=AUTHORIZE))
            self.assertEqual(0,db.commits);self.assertEqual(1,db.rollbacks)
        db=self.use(self.authorize_steps(final=self.f.a.expires_at));self.denied(lambda:self.operator.authorize(self.pair,confirmation=AUTHORIZE))
        self.assertEqual(0,db.commits);self.assertEqual(2,sum(q.startswith('INSERT ') for q,_ in db.queries))
        before=self.f.calls;db=self.use(self.authorize_steps());db.commit_error=True
        self.denied(lambda:self.operator.authorize(self.pair,confirmation=AUTHORIZE))
        self.assertEqual(before+1,self.f.calls);self.assertEqual(1,db.commits)
    def test_review_private_verified_identity_no_mutation(self):
        db=self.use(self.review_steps());c=self.operator.review(self.pair,confirmation=REVIEW)
        self.assertEqual(self.candidate,c);self.assertFalse(c.administrator_authorized)
        self.assertTrue(all(q.startswith(('SHOW ','SELECT ')) for q,_ in db.queries))
        self.assertEqual(1,db.commits)
    def test_review_revoked_expired_foreign_or_corrupt_fail_closed(self):
        for row in (self.f.challenge_row(revoked=True),self.f.challenge_row(active=False),self.f.challenge_row(claimed=None)):
            db=self.use(self.review_steps(challenge=row)[:2]);self.denied(lambda:self.operator.review(self.pair,confirmation=REVIEW))
            self.assertEqual(0,db.commits)
        for c in (replace(self.candidate,subject='email with space'),replace(self.candidate,challenge_digest=b'z'*32),
                  replace(self.candidate,supervision_reference='other'),replace(self.candidate,issuer='foreign')):
            db=self.use(self.review_steps(row=self.candidate_row(c))[:3]);self.denied(lambda:self.operator.review(self.pair,confirmation=REVIEW))
            self.assertEqual(0,db.commits)
        db=self.use(self.review_steps(final=self.f.a.expires_at));self.denied(lambda:self.operator.review(self.pair,confirmation=REVIEW))
        self.assertEqual(0,db.commits)
        db=self.use(self.review_steps());original=db.commit
        def late():original();self.now=self.f.a.expires_at
        db.commit=late;self.denied(lambda:self.operator.review(self.pair,confirmation=REVIEW))
        self.assertEqual(1,db.commits)
    def test_approve_requires_exact_human_subject_and_reuses_atomic_promotion(self):
        args=dict(expected_subject=self.candidate.subject,operator_id='op',clinic_id='clinic',calendar_id='calendar',confirmation=APPROVE)
        self.use(self.review_steps())
        with patch.object(self.operator._approval,'promote',return_value=True) as promote:
            self.assertTrue(self.operator.approve(self.pair,**args))
            called=promote.call_args.kwargs
            self.assertEqual(self.challenge,called['challenge_digest']);self.assertEqual(self.browser,called['browser_digest'])
            self.assertEqual(self.reference,called['supervisor_reference']);a=called['approval']
            self.assertEqual(self.approval_id,a.approval_id);self.assertEqual(self.candidate.subject,a.expected_subject)
            self.assertEqual(self.candidate.expires_at,a.expires_at)
        self.use(self.review_steps())
        with patch.object(self.operator._approval,'promote') as promote:
            self.denied(lambda:self.operator.approve(self.pair,**(args|{'expected_subject':'another-subject'})))
            promote.assert_not_called()
        self.use(self.review_steps())
        with patch.object(self.operator._approval,'promote',side_effect=OperatorStorageRejected('SECRET revocation after review')) as promote:
            self.denied(lambda:self.operator.approve(self.pair,**args));self.assertEqual(1,promote.call_count)
    def test_cli_refuses_noninteractive_and_missing_confirmation_before_secrets(self):
        with patch('sys.stdin',io.StringIO()),patch('sys.stdout',io.StringIO()),patch('sys.stderr',io.StringIO()),patch('getpass.getpass') as secret:
            self.assertEqual(2,main(['authorize']));secret.assert_not_called()
        with patch('sys.stdin.isatty',return_value=True),patch('sys.stdout.isatty',return_value=True),patch('builtins.input',side_effect=[self.pair,'no']),patch('sys.stderr',io.StringIO()),patch('getpass.getpass') as secret:
            self.assertEqual(1,main(['authorize']));secret.assert_not_called()

if __name__=='__main__':unittest.main()
