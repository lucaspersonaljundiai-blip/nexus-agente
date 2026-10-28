"""Real RSA/google-auth verification of synthetic JWTs; fake token endpoint/claim.

No Google identity, PostgreSQL durable claim or operational grant is exercised.
"""
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode
import test_google_oauth_identity as signed
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_identity import GoogleIdentityVerifier
from nexus_adaptacao.google_oauth_official_exchange import GoogleWebClientSecret
from nexus_adaptacao.google_oauth_write_exchange import (
    ClaimedWriteOAuthIntent, VerifiedPendingWriteTokens, WRITE_PURPOSE, WRITE_SCOPES,
    exchange_and_verify_write_code, WriteExchangeRejected)


@unittest.skipUnless(signed.HAS_GOOGLE_AUTH,'Official google-auth required; signatures NOT tested')
class WriteExchangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):signed.SignedFixtureTests.setUpClass()

    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket',side_effect=AssertionError('Network forbidden')).start()
        self.signer=signed.SignedFixtureTests();self.signer.setUp();self.now=self.signer.now
        patch('google.auth._helpers.utcnow',side_effect=lambda:self.now.replace(tzinfo=None)).start()
        self.client=GoogleWebClientSecret('synthetic.apps.googleusercontent.com','synthetic-secret',
            'https://nexus.example.invalid/oauth/google/write/callback')
        self.ctx=OperatorContext('s'*48,'operator','clinic','calendar@example.invalid',
            'synthetic-subject','c'*48,self.now+timedelta(minutes=10))
        self.intent=ClaimedWriteOAuthIntent(self.ctx,'s'*43,'v'*64,'n'*43,
            self.client.client_id,self.client.redirect_uri,self.now+timedelta(minutes=5),
            WRITE_SCOPES,WRITE_PURPOSE)
        self.verifier=GoogleIdentityVerifier(client_id=self.client.client_id,
            certificates={'fixture-key':signed.SignedFixtureTests.public},
            certificates_valid_until=self.now+timedelta(hours=1),
            allowlist=frozenset({(self.ctx.operator_id,self.ctx.clinic_id,
                                 self.ctx.calendar_id,self.ctx.expected_google_account)}))
        self.access='synthetic-access-'+'a'*40;self.refresh='synthetic-refresh-'+'r'*40
        self.code='synthetic-code-1234567890'
        self.changes={};self.claimed=False;self.fetch_error=False;self.delay=0
        self.scopes=list(WRITE_SCOPES);self.bad_signature=False
        self.fetches=[];self.claim=Mock(side_effect=self.take);self.flow=Mock(side_effect=self.make_flow)
        self.clock=Mock(side_effect=lambda:self.now)
        self.query=urlencode({'state':self.intent.state,'code':self.code,'scope':' '.join(WRITE_SCOPES)})

    def take(self,**kwargs):
        self.assertEqual(dict(state=self.intent.state,context=self.ctx,now=self.now,purpose=WRITE_PURPOSE),kwargs)
        if self.claimed:raise RuntimeError('Consumed or uncertain')
        self.claimed=True
        return self.intent

    def make_flow(self,config,**kwargs):
        self.assertEqual('https://oauth2.googleapis.com/token',config['web']['token_uri'])
        self.assertEqual([self.client.redirect_uri],config['web']['redirect_uris'])
        self.assertEqual(list(WRITE_SCOPES),kwargs['scopes'])
        self.assertEqual(self.intent.pkce_verifier,kwargs['code_verifier'])
        claims=dict(aud=self.client.client_id,sub=self.ctx.expected_google_account,
            nonce=self.intent.nonce,at_hash=self.signer.b64(sha256(self.access.encode()).digest()[:16]))
        token=self.signer.signed(claims|self.changes)
        if self.bad_signature:token=token.rsplit('.',1)[0]+'.AAAA'
        credentials=SimpleNamespace(token=self.access,refresh_token=self.refresh,
            granted_scopes=self.scopes,expiry=self.now+timedelta(hours=1),id_token=token)
        def fetch(**params):
            self.fetches.append(params);self.now+=timedelta(seconds=self.delay)
            if self.fetch_error:raise RuntimeError(self.code+self.access+self.client.client_secret)
        return SimpleNamespace(credentials=credentials,fetch_token=fetch)

    def exchange(self,**changes):
        args=dict(context=self.ctx,raw_callback_query=self.query,client=self.client,
            identity_verifier=self.verifier,claim_write_intent=self.claim,
            flow_factory=self.flow,clock=self.clock,enabled=True)
        return exchange_and_verify_write_code(**(args|changes))

    def denied(self,**changes):
        with self.assertRaisesRegex(WriteExchangeRejected,
                '^Write OAuth exchange unavailable; do not retry this callback$') as raised:
            self.exchange(**changes)
        self.assertTrue(raised.exception.__suppress_context__)
        self.assertNotIn(self.access,str(raised.exception))

    def test_default_off_and_missing_claim_do_no_io(self):
        self.denied(enabled=False);self.denied(enabled=1)
        self.denied(claim_write_intent=None)
        self.claim.assert_not_called();self.flow.assert_not_called();self.clock.assert_not_called()

    def test_expired_certificates_reject_before_claim_and_factory(self):
        self.verifier.certificates_valid_until=self.now
        self.denied()
        self.claim.assert_not_called();self.flow.assert_not_called()

    def test_certificates_expiring_during_factory_prevent_token_fetch(self):
        self.verifier.certificates_valid_until=self.now+timedelta(seconds=30)
        original=self.make_flow
        def factory(*args,**kwargs):
            flow=original(*args,**kwargs)
            self.now=self.verifier.certificates_valid_until
            return flow
        self.flow.side_effect=factory
        self.denied();self.assertTrue(self.claimed);self.assertEqual([],self.fetches)

    def test_exact_write_oidc_returns_signed_verified_transient_not_authority(self):
        result=self.exchange()
        self.assertIs(type(result),VerifiedPendingWriteTokens)
        self.assertEqual(self.ctx.expected_google_account,result.google_account)
        self.assertEqual(WRITE_SCOPES,result.granted_scopes)
        self.assertEqual(dict(code=self.code,timeout=10,allow_redirects=False),self.fetches[0])
        self.assertFalse(hasattr(result,'grant'));self.assertFalse(hasattr(result,'consent_ref'))
        self.assertFalse(hasattr(result,'id_token'))
        for secret in (self.access,self.refresh,self.ctx.expected_google_account):self.assertNotIn(secret,repr(result))
        self.denied();self.assertEqual(1,len(self.fetches))

    def test_callback_scope_order_optional_and_readonly_or_ambiguous_rejected(self):
        for scope in ('openid '+WRITE_SCOPES[0],None):
            self.claimed=False
            params={'state':self.intent.state,'code':self.code}
            if scope is not None:params['scope']=scope
            self.query=urlencode(params);self.exchange()
        before=self.claim.call_count
        for scope in (WRITE_SCOPES[0]+'.readonly openid',' '.join(WRITE_SCOPES)+' email',
                      WRITE_SCOPES[0]+' openid openid'):
            self.query=urlencode({'state':self.intent.state,'code':self.code,'scope':scope});self.denied()
        self.query=urlencode({'state':self.intent.state,'code':self.code})+'&scope=openid&scope=openid'
        self.denied();self.assertEqual(before,self.claim.call_count)

    def test_exact_token_scope_rejects_readonly_extra_duplicates(self):
        for scopes in ([WRITE_SCOPES[0]+'.readonly','openid'],list(WRITE_SCOPES)+['email'],
                       [WRITE_SCOPES[0],WRITE_SCOPES[0]],['openid']):
            self.claimed=False;self.scopes=scopes;self.denied()

    def test_signed_nonce_hash_audience_subject_signature_required(self):
        for changes in ({'nonce':'foreign'},{'at_hash':'foreign'},{'aud':'foreign'},
                        {'sub':'foreign'},{'exp':int(self.now.timestamp())-1}):
            self.claimed=False;self.changes=changes;self.denied()
        self.claimed=False;self.changes={};self.bad_signature=True;self.denied()

    def test_claim_binding_namespace_and_deadline_reject_before_provider(self):
        original=self.intent
        for changes in ({'purpose':'readonly'},{'scopes':(WRITE_SCOPES[0]+'.readonly','openid')},
                        {'state':'x'*43},{'client_id':'foreign'},
                        {'redirect_uri':'https://foreign.invalid/callback'},
                        {'context':replace(self.ctx,csrf_token='x'*48)},
                        {'nonce':'short'},{'pkce_verifier':'short'},{'expires_at':self.now}):
            self.intent=replace(original,**changes);self.claim=Mock(return_value=self.intent)
            self.denied()
        self.flow.assert_not_called()

    def test_provider_decline_burns_claim_without_exchange(self):
        self.query=urlencode({'state':self.intent.state,'error':'access_denied'})
        self.denied();self.assertTrue(self.claimed);self.denied();self.flow.assert_not_called()

    def test_provider_failure_and_late_exchange_no_retry_or_success(self):
        self.fetch_error=True;self.denied();self.denied();self.assertEqual(1,len(self.fetches))
        self.fetch_error=False;self.claimed=False;self.delay=300;self.denied()

    def test_verification_expiring_at_deadline_and_clock_rollback_rejected(self):
        original=GoogleIdentityVerifier.verify
        def slow(verifier,**args):
            result=original(verifier,**args);self.now=self.intent.expires_at;return result
        with patch.object(GoogleIdentityVerifier,'verify',slow):self.denied()
        self.claimed=False;self.now=self.intent.expires_at-timedelta(minutes=5)
        times=iter([self.now,self.now-timedelta(seconds=1)])
        self.denied(clock=lambda:next(times))


if __name__=='__main__':unittest.main()
