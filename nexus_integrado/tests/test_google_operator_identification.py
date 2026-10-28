"""Locked in-memory fixture ONLY; signed RSA tokens, no network/PG or grants."""
from dataclasses import replace
from datetime import timedelta
from threading import Lock
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs,urlsplit,urlencode
from unittest.mock import patch
import unittest
import test_google_operator_login as fixtures
from nexus_adaptacao.google_operator_login import _digest
from nexus_adaptacao.google_oauth_official_exchange import GoogleWebClientSecret
from nexus_adaptacao.google_operator_identification import (
    GoogleOperatorIdentification, SupervisorChallenge, IdentificationRejected)

class FakeIdentificationStore:
    def __init__(self,approval):
        self.approval=approval;self.used=False;self.items={};self.claimed={};self.lock=Lock()
    def claim_supervisor(self,challenge,browser,now):
        with self.lock:
            a=self.approval
            if self.used or challenge!=a.challenge_digest or browser!=a.browser_digest or now>=a.expires_at:raise PermissionError()
            self.used=True;return a
    def put_identification(self,record,now):
        with self.lock:
            if record.login.state_digest in self.items:raise PermissionError()
            self.items[record.login.state_digest]=record
    def take_identification(self,state,preauth,csrf,challenge,browser,now):
        with self.lock:
            record=self.items[state];intent=record.login;a=record.supervision
            if (preauth!=intent.preauth_digest or csrf!=intent.csrf_digest or challenge!=a.challenge_digest or browser!=a.browser_digest):raise PermissionError()
            del self.items[state];self.claimed[state]=intent
            if now>=min(intent.expires_at,a.expires_at):raise PermissionError()
            return record

class IdentificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.GoogleLoginTests.setUpClass()
    def setUp(self):
        self.f=fixtures.GoogleLoginTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.challenge='a'*43;self.browser='b'*43
        approval=SupervisorChallenge('supervisor-review-fixture',_digest(b'identification-supervisor',self.challenge),
            _digest(b'identification-browser',self.browser),self.f.now,self.f.now+timedelta(minutes=5))
        self.store=FakeIdentificationStore(approval);self.f.repo=self.store
        self.client=GoogleWebClientSecret(fixtures.CLIENT,'synthetic-client-secret',fixtures.ORIGIN+'/operator/identify/callback')
        self.app=GoogleOperatorIdentification(client=self.client,verifier=self.f.verifier,
            store=self.store,flow_factory=self.f.factory,clock=lambda:self.f.now,enabled=True)
        self.net=patch('socket.socket',side_effect=AssertionError('No network'));self.net.start();self.addCleanup(self.net.stop)
    def begin(self):
        start=self.app.begin(supervisor_challenge=self.challenge,browser_secret=self.browser)
        state=parse_qs(urlsplit(start.authorization_url).query)['state'][0]
        return start,state,start.preauth_cookie.split(';')[0].split('=',1)[1]
    def finish(self,started,**changes):
        start,state,cookie=started
        args=dict(raw_query=urlencode({'state':state,'code':'synthetic-code-long'}),preauth_cookie=cookie,
            csrf_token=start.csrf_token,supervisor_challenge=self.challenge,browser_secret=self.browser)
        args.update(changes);return self.app.complete(**args)
    def test_signed_identity_has_no_admin_session_or_tokens(self):
        start=self.begin();self.assertTrue(start[0].preauth_cookie.startswith("__Host-nexus_operator_identification="));result=self.finish(start)
        self.assertEqual(fixtures.SUBJECT,result.subject)
        self.assertEqual(self.store.approval.challenge_digest,result.challenge_digest)
        self.assertFalse(result.operator_authenticated);self.assertFalse(result.administrator_authorized)
        self.assertFalse(hasattr(result,'cookie'));self.assertFalse(hasattr(result,'access_token'))
        self.assertNotIn(fixtures.SUBJECT,repr(result));self.assertEqual(1,len(self.f.exchange_calls))
        with self.assertRaises(IdentificationRejected):self.finish(start)
        self.assertEqual(1,len(self.f.exchange_calls))
    def test_supervisor_challenge_is_one_use_before_provider(self):
        self.begin()
        with self.assertRaises(IdentificationRejected):self.begin()
        self.assertEqual([],self.f.exchange_calls)
    def test_unknown_supervisor_cannot_start_first_arrival(self):
        with self.assertRaises(IdentificationRejected):self.app.begin(supervisor_challenge='z'*43,browser_secret=self.browser)
        self.assertFalse(self.store.used);self.assertEqual({},self.store.items)
    def test_foreign_browser_cannot_burn_start_or_callback(self):
        with self.assertRaises(IdentificationRejected):self.app.begin(supervisor_challenge=self.challenge,browser_secret='z'*43)
        started=self.begin()
        with self.assertRaises(IdentificationRejected):self.finish(started,browser_secret='z'*43)
        self.assertEqual(fixtures.SUBJECT,self.finish(started).subject)
    def test_nonce_audience_issuer_fail_without_candidate(self):
        for claims in ({'nonce':'wrong'},{'aud':'foreign'},{'iss':'foreign'}):
            with self.subTest(claims=claims):
                self.setUp();started=self.begin();self.f.claim_changes=claims
                with self.assertRaises(IdentificationRejected):self.finish(started)
                with self.assertRaises(IdentificationRejected):self.finish(started)
                self.assertEqual(1,len(self.f.exchange_calls))
    def test_expiry_during_provider_and_claim_rejected(self):
        started=self.begin();self.f.advance_exchange=timedelta(minutes=5)
        with self.assertRaises(IdentificationRejected):self.finish(started)
        self.assertEqual(1,len(self.f.exchange_calls))
    def test_delayed_claim_never_contacts_provider(self):
        started=self.begin();take=self.store.take_identification
        def delayed(*args):
            result=take(*args);self.f.now+=timedelta(minutes=6);return result
        self.store.take_identification=delayed
        with self.assertRaises(IdentificationRejected):self.finish(started)
        self.assertEqual([],self.f.exchange_calls)
    def test_expiry_during_verification_rejected(self):
        started=self.begin();original=type(self.f.verifier).verify
        def delayed(verifier,**kwargs):
            result=original(verifier,**kwargs);self.f.now+=timedelta(minutes=5);return result
        with patch.object(type(self.f.verifier),'verify',delayed):
            with self.assertRaises(IdentificationRejected):self.finish(started)
    def test_backward_claim_clock_never_contacts_provider(self):
        started=self.begin();take=self.store.take_identification
        def backward(*args):
            result=take(*args);self.f.now-=timedelta(seconds=1);return result
        self.store.take_identification=backward
        with self.assertRaises(IdentificationRejected):self.finish(started)
        self.assertEqual([],self.f.exchange_calls)
    def test_preauth_csrf_and_supervisor_callback_binding(self):
        started=self.begin()
        for changes in ({'preauth_cookie':'z'*43},{'csrf_token':'z'*43},{'supervisor_challenge':'z'*43}):
            with self.assertRaises(IdentificationRejected):self.finish(started,**changes)
        self.assertEqual([],self.f.exchange_calls)
        self.assertEqual(fixtures.SUBJECT,self.finish(started).subject)
    def test_concurrent_callback_returns_only_one_candidate(self):
        started=self.begin()
        def complete(_):
            try:return self.finish(started)
            except IdentificationRejected:return None
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(complete,range(2)))
        self.assertEqual(1,sum(r is not None for r in results));self.assertEqual(1,len(self.f.exchange_calls))
    def test_default_disabled_no_store_or_provider(self):
        self.app.enabled=False
        with self.assertRaises(IdentificationRejected):self.begin()
        self.assertFalse(self.store.used);self.assertEqual([],self.f.exchange_calls)
    def test_provider_error_redacted_and_no_retry(self):
        started=self.begin();self.f.transport_error=True
        with self.assertRaises(IdentificationRejected) as caught:self.finish(started)
        self.assertNotIn('SECRET',str(caught.exception))
        with self.assertRaises(IdentificationRejected):self.finish(started)
        self.assertEqual(1,len(self.f.exchange_calls))
    def test_extra_scope_not_accepted(self):
        started=self.begin();self.f.scopes=['openid','https://www.googleapis.com/auth/calendar']
        with self.assertRaises(IdentificationRejected):self.finish(started)

if __name__=='__main__':unittest.main()
