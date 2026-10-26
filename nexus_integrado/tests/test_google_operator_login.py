"""Synthetic lock-based repository + genuine RSA signatures; no Google/real DB."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from threading import Lock
from urllib.parse import parse_qs,urlsplit,urlencode
from hashlib import sha256
from base64 import urlsafe_b64encode
import json
import unittest
from unittest.mock import Mock,patch

from nexus_adaptacao.google_operator_login import (
    GoogleOperatorLogin,GoogleLoginIdentityVerifier,SupervisedFirstAdmin,
    LoginRejected,LoginIntent,session_digest,
)
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_operator_session import (
    AuthenticatedOperatorSession,GoogleOAuthOperatorSessionResolver,
)
from nexus_adaptacao.google_oauth_official_exchange import GoogleWebClientSecret

CLIENT='operator-fixture.apps.googleusercontent.com'
ORIGIN='https://login-fixture.example.invalid'
SUBJECT='verified-subject-fixture'


class AtomicFakeRepository:
    """Test double ONLY. Lock proves algorithm contract, not durable PG behavior."""
    def __init__(self,approval,clock):
        self.clock=clock
        self.lock=Lock();self.intents={};self.claimed={};self.approvals={approval.approval_id:approval}
        self.used=set();self.principals={};self.sessions={};self.revoked=[]
        self.commit_count=0;self.unknown_outcome=False

    def put_intent(self,intent,now):
        with self.lock:
            if intent.state_digest in self.intents or intent.state_digest in self.claimed:raise PermissionError()
            self.intents[intent.state_digest]=intent

    def take_intent(self,state_digest,preauth_digest,csrf_digest,now):
        with self.lock:
            intent=self.intents.get(state_digest)
            if intent is None or intent.preauth_digest!=preauth_digest or intent.csrf_digest!=csrf_digest:raise PermissionError()
            del self.intents[state_digest] # burned even if expired
            if not intent.created_at<=now<intent.expires_at:raise PermissionError()
            self.claimed[state_digest]=intent
            return intent

    def commit_login(self,*,intent,issuer,subject,session_digest,session_id,csrf_token,now,expires_at,deadline):
        with self.lock:
            actual=self.clock()  # re-read AFTER acquiring the transaction lock
            if not now<=actual<deadline or deadline>min(intent.expires_at,expires_at):raise PermissionError()
            if intent.bootstrap and deadline>intent.bootstrap.expires_at:raise PermissionError()
            now=actual
            if self.claimed.get(intent.state_digest) is not intent or not now<intent.expires_at:raise PermissionError()
            if issuer!='https://accounts.google.com' or session_digest in self.sessions:raise PermissionError()
            bootstrap=intent.bootstrap
            if bootstrap:
                if (self.approvals.get(bootstrap.approval_id)!=bootstrap or bootstrap.approval_id in self.used
                        or now>=bootstrap.expires_at or bootstrap.expected_subject!=subject
                        or (issuer,subject) in self.principals
                        or any(p.clinic_id==bootstrap.clinic_id for p in self.principals.values())):raise PermissionError()
                principal=bootstrap
            else:
                principal=self.principals.get((issuer,subject))
                if principal is None:raise PermissionError()
            old=intent.previous_session_digest
            if old is not None:
                previous=self.sessions.get(old)
                if (previous is None or previous.revoked or previous.context.expected_google_account!=subject
                        or previous.context.operator_id!=principal.operator_id):raise PermissionError()
            # No writes above this line: commit all mutations under the same lock.
            context=OperatorContext(session_id,principal.operator_id,principal.clinic_id,
                                    principal.calendar_id,subject,csrf_token,expires_at)
            record=AuthenticatedOperatorSession(context,now,False,True)
            # Fake has no DB commit. This second clock barrier models the required
            # pre-COMMIT check; durable rollback/clock semantics still need PG tests.
            if not now<=self.clock()<deadline:raise PermissionError()
            if bootstrap:
                self.used.add(bootstrap.approval_id);self.principals[(issuer,subject)]=principal
            if old is not None:
                self.sessions[old]=replace(self.sessions[old],revoked=True);self.revoked.append(old)
            self.sessions[session_digest]=record
            del self.claimed[intent.state_digest]
            self.commit_count+=1
            if self.unknown_outcome:raise TimeoutError('SECRET OUTCOME DO NOT ECHO')
            return record


class GoogleLoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_google_oauth_identity import SignedFixtureTests
        SignedFixtureTests.setUpClass()
        cls.key,cls.public=SignedFixtureTests.key,SignedFixtureTests.public

    def setUp(self):
        self.now=datetime.now(timezone.utc)
        self.approval=SupervisedFirstAdmin('supervised-approval-fixture',SUBJECT,'operator-fixture',
            'clinic-fixture','calendar-fixture',self.now+timedelta(minutes=10))
        self.repo=AtomicFakeRepository(self.approval,clock=lambda:self.now)
        self.verifier=GoogleLoginIdentityVerifier(client_id=CLIENT,
            certificates={'fixture-key':self.public},certificates_valid_until=self.now+timedelta(minutes=20))
        self.client=GoogleWebClientSecret(CLIENT,'synthetic-confidential-secret',ORIGIN+'/operator/login/callback')
        self.factory_calls=[];self.exchange_calls=[];self.claim_changes={};self.header_changes={}
        self.scopes=['openid'];self.claim_remove=();self.transport_error=False;self.advance_exchange=timedelta()
        self.app=self.build()

    def build(self,**changes):
        args=dict(client=self.client,verifier=self.verifier,repository=self.repo,
                  flow_factory=self.factory,clock=lambda:self.now,enabled=True)
        args.update(changes)
        return GoogleOperatorLogin(**args)

    @staticmethod
    def b64(value):return urlsafe_b64encode(value).rstrip(b'=').decode()

    def signed(self,nonce):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        claims=dict(iss='https://accounts.google.com',aud=CLIENT,sub=SUBJECT,
            iat=int(self.now.timestamp())-1,exp=int(self.now.timestamp())+300,nonce=nonce,
            at_hash=self.b64(sha256(b'synthetic-access-token').digest()[:16]))
        claims.update(self.claim_changes)
        for name in self.claim_remove:claims.pop(name,None)
        header=dict(alg='RS256',kid='fixture-key',typ='JWT');header.update(self.header_changes)
        body='.'.join(self.b64(json.dumps(x,separators=(',',':')).encode()) for x in (header,claims)).encode()
        return body.decode()+'.'+self.b64(self.key.sign(body,padding.PKCS1v15(),hashes.SHA256()))

    def factory(self,config,**kwargs):
        self.factory_calls.append((config,kwargs))
        digest=sha256(b'login-state\x00'+kwargs['state'].encode()).digest()
        intent=self.repo.claimed[digest]
        owner=self
        class Flow:
            def fetch_token(self,**args):
                owner.exchange_calls.append(args)
                if owner.transport_error:raise RuntimeError('RAW SECRET PROVIDER CODE')
                owner.now+=owner.advance_exchange
                self.credentials=SimpleNamespace(id_token=owner.signed(intent.nonce),
                    token='synthetic-access-token',granted_scopes=owner.scopes)
        return Flow()

    def begin(self,**changes):
        args=dict(bootstrap=self.approval);args.update(changes)
        start=self.app.begin(**args)
        params=parse_qs(urlsplit(start.authorization_url).query)
        preauth=start.preauth_cookie.split(';')[0].split('=',1)[1]
        return start,params['state'][0],preauth

    def finish(self,started,query=None,**changes):
        with patch('socket.socket',side_effect=AssertionError('No network')):
            return self._finish_under_network_guard(started,query=query,**changes)

    def _finish_under_network_guard(self,started,query=None,**changes):
        # Caller owns one process-global guard for the full worker lifetime.
        start,state,preauth=started
        args=dict(raw_query=query or urlencode({'state':state,'code':'synthetic-code-long'}),
                  preauth_cookie=preauth,csrf_token=start.csrf_token)
        args.update(changes)
        return self.app.complete(**args)

    def test_disabled_default_never_creates_intent_or_calls_provider(self):
        self.app=self.build(enabled=False)
        with self.assertRaises(LoginRejected):self.app.begin(bootstrap=self.approval)
        with self.assertRaises(LoginRejected):self.app.complete(raw_query='x',preauth_cookie='x',csrf_token='x')
        self.assertEqual({},self.repo.intents);self.assertEqual([],self.exchange_calls)

    def test_success_bootstrap_signed_login_has_no_calendar_grant(self):
        started=self.begin();params=parse_qs(urlsplit(started[0].authorization_url).query)
        self.assertEqual(['openid'],params['scope']);self.assertEqual(['online'],params['access_type'])
        self.assertEqual(['S256'],params['code_challenge_method']);self.assertNotIn('code_verifier',params)
        result=self.finish(started)
        self.assertEqual(SUBJECT,result.session.context.expected_google_account)
        self.assertEqual({self.approval.approval_id},self.repo.used)
        self.assertEqual(1,len(self.repo.principals));self.assertEqual(1,self.repo.commit_count)
        self.assertIn('Secure; HttpOnly; Path=/; SameSite=Lax',result.session_cookie)
        self.assertNotIn('Domain=',result.session_cookie);self.assertIn('Max-Age=0',result.clear_preauth_cookie)
        self.assertEqual(['openid'],self.factory_calls[0][1]['scopes'])
        self.assertEqual(self.factory_calls[0][1]['code_verifier'],self.exchange_calls[0]['code_verifier'])

    def test_session_is_accepted_by_existing_resolver(self):
        result=self.finish(self.begin())
        resolver=GoogleOAuthOperatorSessionResolver(origin=ORIGIN,
            load_session_by_digest=self.repo.sessions.get,clock=lambda:self.now)
        ctx=resolver({'wsgi.url_scheme':'https','HTTP_HOST':ORIGIN[8:],
                      'HTTP_COOKIE':result.session_cookie.split(';')[0]})
        self.assertIs(result.session.context,ctx)

    def test_replay_callback_does_not_exchange_twice(self):
        started=self.begin();self.finish(started)
        with self.assertRaises(LoginRejected):self.finish(started)
        self.assertEqual(1,len(self.exchange_calls));self.assertEqual(1,self.repo.commit_count)

    def test_foreign_preauth_or_csrf_does_not_burn_rightful_state(self):
        started=self.begin()
        for name in ('preauth_cookie','csrf_token'):
            with self.assertRaises(LoginRejected):self.finish(started,**{name:'z'*43})
        self.assertEqual(1,len(self.repo.intents));self.assertEqual([],self.exchange_calls)
        self.finish(started)

    def test_bootstrap_wrong_subject_rejected_even_signed(self):
        self.claim_changes={'sub':'different-verified-subject'}
        with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.assertEqual(set(),self.repo.used);self.assertEqual({},self.repo.sessions)

    def test_unregistered_supervision_cannot_enroll_first_arrival(self):
        self.repo.approvals.clear()
        with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.assertEqual({},self.repo.principals);self.assertEqual({},self.repo.sessions)

    def test_email_hd_authuser_do_not_enroll_unapproved_subject(self):
        self.claim_changes={'sub':'unapproved','email':'owner@example.invalid','email_verified':True,'hd':'example.invalid'}
        started=self.begin()
        query=urlencode({'state':started[1],'code':'synthetic-code-long','authuser':'0','hd':'example.invalid'})
        with self.assertRaises(LoginRejected):self.finish(started,query=query)
        self.assertEqual({},self.repo.principals)

    def test_bootstrap_one_use_across_distinct_intents(self):
        first,second=self.begin(),self.begin();self.finish(first)
        with self.assertRaises(LoginRejected):self.finish(second)
        self.assertEqual(1,self.repo.commit_count)

    def test_concurrent_bootstrap_exactly_one_admin_and_session(self):
        starts=[self.begin(),self.begin()]
        def run(start):
            try:self._finish_under_network_guard(start);return True
            except LoginRejected:return False
        # No real network possible: injected fake flow only.
        with patch('socket.socket',side_effect=AssertionError('No network')):
            with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(run,starts))
        self.assertEqual(1,sum(results));self.assertEqual(1,self.repo.commit_count)
        self.assertEqual(1,len(self.repo.sessions));self.assertEqual(1,len(self.repo.principals))

    def test_second_approval_cannot_replace_existing_principal(self):
        self.finish(self.begin())
        other=replace(self.approval,approval_id='other-approval',clinic_id='other-clinic')
        self.repo.approvals[other.approval_id]=other
        with self.assertRaises(LoginRejected):self.finish(self.begin(bootstrap=other))
        principal=self.repo.principals[('https://accounts.google.com',SUBJECT)]
        self.assertEqual('clinic-fixture',principal.clinic_id)
        self.assertNotIn(other.approval_id,self.repo.used)

    def test_concurrent_callback_one_exchange_only(self):
        started=self.begin()
        def run(_):
            try:self._finish_under_network_guard(started);return True
            except LoginRejected:return False
        with patch('socket.socket',side_effect=AssertionError('No network')):
            with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(run,range(2)))
        self.assertEqual(1,sum(results));self.assertEqual(1,len(self.exchange_calls))
        self.assertEqual(1,self.repo.commit_count)

    def test_normal_login_requires_preexisting_authorized_principal(self):
        with self.assertRaises(LoginRejected):self.finish(self.begin(bootstrap=None))
        self.assertEqual({},self.repo.principals)

    def test_normal_login_rotates_old_cookie_and_csrf(self):
        first=self.finish(self.begin());old=first.session_cookie.split(';')[0].split('=',1)[1]
        second=self.finish(self.begin(bootstrap=None,previous_session_cookie=old))
        self.assertNotEqual(first.session_cookie,second.session_cookie)
        self.assertNotEqual(first.csrf_token,second.csrf_token)
        self.assertNotEqual(first.session.context.session_id,second.session.context.session_id)
        self.assertTrue(self.repo.sessions[session_digest(old)].revoked)
        self.assertEqual(2,self.repo.commit_count)

    def test_rotation_cannot_revoke_other_operator_session(self):
        first=self.finish(self.begin());old=first.session_cookie.split(';')[0].split('=',1)[1]
        record=self.repo.sessions[session_digest(old)]
        self.repo.sessions[session_digest(old)]=replace(record,context=replace(record.context,operator_id='other'))
        with self.assertRaises(LoginRejected):self.finish(self.begin(bootstrap=None,previous_session_cookie=old))
        self.assertFalse(self.repo.sessions[session_digest(old)].revoked)
        self.assertEqual(1,self.repo.commit_count)

    def test_invalid_signature_claims_nonce_and_headers(self):
        for changes in ({'iss':'https://evil.invalid'},{'aud':'wrong'},{'azp':'wrong'},
                        {'exp':int(self.now.timestamp())-1},{'iat':int(self.now.timestamp())+60},
                        {'nbf':int(self.now.timestamp())+60},{'nonce':'wrong'}, {'sub':None}):
            with self.subTest(field=next(iter(changes))):
                self.claim_changes=changes
                with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.claim_changes={}
        for header in ({'alg':'none'},{'kid':'unknown'},{'jku':'https://evil.invalid'}):
            self.header_changes=header
            with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.assertEqual({},self.repo.sessions)

    def test_tampered_signature_rejected(self):
        original=self.signed
        def broken(nonce):
            token=original(nonce);parts=token.split('.')
            parts[2]=('A' if parts[2][0]!='A' else 'B')+parts[2][1:]
            return '.'.join(parts)
        self.signed=broken
        with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.assertEqual({},self.repo.sessions)

    def test_at_hash_required_and_validated(self):
        self.claim_remove=('at_hash',)
        with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.claim_remove=()
        self.claim_changes={'at_hash':'wrong'}
        with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.claim_changes={'at_hash':self.b64(sha256(b'synthetic-access-token').digest()[:16])}
        self.finish(self.begin())

    def test_unknown_commit_outcome_no_cookie_and_no_callback_retry(self):
        self.repo.unknown_outcome=True;started=self.begin()
        with self.assertRaises(LoginRejected) as got:self.finish(started)
        self.assertNotIn('SECRET',str(got.exception));self.assertEqual(1,self.repo.commit_count)
        with self.assertRaises(LoginRejected):self.finish(started)
        self.assertEqual(1,len(self.exchange_calls))

    def test_google_transport_failure_redacted_and_state_burned(self):
        self.transport_error=True;started=self.begin()
        with self.assertRaises(LoginRejected) as got:self.finish(started)
        self.assertNotIn('RAW SECRET',str(got.exception));self.assertIsNone(got.exception.__cause__)
        with self.assertRaises(LoginRejected):self.finish(started)
        self.assertEqual(1,len(self.exchange_calls));self.assertEqual({},self.repo.sessions)

    def test_expiry_during_exchange_rejected(self):
        self.advance_exchange=timedelta(minutes=6)
        with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.assertEqual({},self.repo.sessions)

    def test_expired_state_and_supervision_fail_closed(self):
        started=self.begin();self.now+=timedelta(minutes=6)
        with self.assertRaises(LoginRejected):self.finish(started)
        self.assertEqual([],self.exchange_calls)
        self.now+=timedelta(minutes=5)
        with self.assertRaises(LoginRejected):self.begin()

    def test_no_calendar_scopes_or_refresh_grants_accepted(self):
        for scopes in ([],['openid','https://www.googleapis.com/auth/calendar.events.readonly']):
            self.scopes=scopes
            with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.assertEqual({},self.repo.sessions)

    def test_query_ambiguity_and_controls_rejected_before_exchange(self):
        started=self.begin();state=started[1]
        for query in ('state='+state+'&state='+state+'&code=long-code-fixture',
                      'state='+state+'&code=long-code-fixture&extra=x',
                      'state='+state+'&code=%0A', 'state='+state+'&code=%zz',
                      'state='+state+'&code=long-code-fixture&scope=calendar'):
            with self.assertRaises(LoginRejected):self.finish(started,query=query)
        self.assertEqual([],self.exchange_calls);self.assertEqual(1,len(self.repo.intents))

    def test_provider_decline_burns_valid_state_without_exchange(self):
        started=self.begin()
        with self.assertRaises(LoginRejected):self.finish(started,query=urlencode({'state':started[1],'error':'access_denied'}))
        with self.assertRaises(LoginRejected):self.finish(started)
        self.assertEqual([],self.exchange_calls)

    def test_calendar_callback_namespace_forbidden(self):
        with self.assertRaises(ValueError):self.build(client=replace(self.client,redirect_uri=ORIGIN+'/oauth/google/callback'))

    def test_expired_certificates_and_missing_official_library(self):
        self.verifier.certificates_valid_until=self.now
        with self.assertRaises(LoginRejected):self.begin()
        self.verifier.certificates_valid_until=self.now+timedelta(minutes=20)
        started=self.begin()
        with patch.dict('sys.modules',{'google.auth':None}):
            with self.assertRaises(LoginRejected):self.finish(started)
        self.assertEqual({},self.repo.sessions)

    def test_corrupt_or_cross_profile_intent_rejected_before_exchange(self):
        for changes in ({'profile':'calendar-profile'}, {'nonce':'bad'}, {'verifier':'bad'},
                        {'client_id':'other'}, {'redirect_uri':'https://other.invalid/callback'}):
            started=self.begin();key=sha256(b'login-state\x00'+started[1].encode()).digest()
            self.repo.intents[key]=replace(self.repo.intents[key],**changes)
            with self.assertRaises(LoginRejected):self.finish(started)
        self.assertEqual([],self.exchange_calls)

    def test_expiry_during_storage_returns_no_cookie(self):
        original=self.repo.commit_login
        def slow_commit(**kwargs):
            result=original(**kwargs)
            self.now=kwargs['expires_at']
            return result
        self.repo.commit_login=slow_commit
        with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.assertEqual(1,self.repo.commit_count) # outcome must be reconciled

    def test_transaction_checks_fresh_clock_after_delay_6_and_11_minutes(self):
        self.claim_changes={'exp':int(self.now.timestamp())+3600}
        original=self.repo.commit_login
        for minutes in (6,11):
            started=self.begin()
            saved_now=self.now
            def delayed_commit(**kwargs):
                self.now+=timedelta(minutes=minutes)
                return original(**kwargs)
            self.repo.commit_login=delayed_commit
            with self.assertRaises(LoginRejected):self.finish(started)
            self.assertEqual(0,self.repo.commit_count)
            self.assertEqual({},self.repo.sessions)
            self.assertEqual(set(),self.repo.used)
            self.now=saved_now
        self.repo.commit_login=original

    def test_postcommit_deadline_withholds_cookie_even_if_write_was_acknowledged(self):
        self.claim_changes={'exp':int(self.now.timestamp())+3600}
        original=self.repo.commit_login
        def late_ack(**kwargs):
            result=original(**kwargs)
            self.now+=timedelta(minutes=11)
            return result
        self.repo.commit_login=late_ack
        with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.assertEqual(1,self.repo.commit_count) # requires supervised reconciliation

    def test_expiry_during_signature_verification_prevents_transaction(self):
        self.claim_changes={'exp':int(self.now.timestamp())+3600}
        original=self.verifier.verify
        def slow_verify(**kwargs):
            result=original(**kwargs)
            self.now+=timedelta(minutes=6)
            return result
        self.verifier.verify=slow_verify
        commit=Mock(wraps=self.repo.commit_login)
        self.repo.commit_login=commit
        with self.assertRaises(LoginRejected):self.finish(self.begin())
        commit.assert_not_called()
        self.assertEqual({},self.repo.sessions)

    def test_delayed_or_backward_state_claim_never_calls_provider(self):
        original=self.repo.take_intent
        for delta in (timedelta(minutes=6),timedelta(minutes=5),timedelta(seconds=-1)):
            started=self.begin();saved=self.now
            def delayed_claim(*args):
                result=original(*args);self.now+=delta;return result
            self.repo.take_intent=delayed_claim
            with self.assertRaises(LoginRejected):self.finish(started)
            self.assertEqual([],self.factory_calls)
            self.assertEqual([],self.exchange_calls)
            self.assertEqual(0,self.repo.commit_count)
            self.now=saved
        self.repo.take_intent=original

    def test_repr_does_not_disclose_cookies_nonce_pkce_subject(self):
        started=self.begin();intent=next(iter(self.repo.intents.values()))
        result=self.finish(started)
        text=repr(started[0])+repr(intent)+repr(self.approval)+repr(result)
        for value in (SUBJECT,intent.nonce,intent.verifier,started[2],result.csrf_token):self.assertNotIn(value,text)


if __name__=='__main__':unittest.main()
