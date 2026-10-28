"""Synthetic begin->durable-model claim->real signed JWT checks->vault ACK.

All DBAPI stores and provider results are synthetic; no PG/Google authority,
operational policy, actual browser route or external access is established.
"""
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
from urllib.parse import parse_qs,urlsplit,urlencode
import test_google_oauth_write_exchange as exchange_fixture
import test_google_oauth_write_intents_pg as intent_fixture
import test_google_oauth_write_vault_pg as vault_fixture
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher,_digest
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver,AuthenticatedOperatorSession,COOKIE_NAME
from nexus_adaptacao.google_oauth_write_intents_pg import PostgresWriteOAuthIntentStore
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
from nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
from nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
from nexus_adaptacao.google_write_enrollment import GoogleWriteEnrollment,WriteEnrollmentRejected
from test_google_oauth_pg_storage import FixtureKeys


class PolicyDatabase:
    def __init__(self,clock):self.clock=clock;self.rows={};self.calls=[];self.fail=False
    def connect(self):return PolicyConnection(self)


class PolicyConnection:
    autocommit=False
    def __init__(self,db):self.db=db;self.result=None
    def cursor(self):return self
    def fetchone(self):return self.result
    def close(self):pass
    def commit(self):pass
    def rollback(self):pass
    def execute(self,sql,params=()):
        self.db.calls.append((sql,params))
        if self.db.fail:raise RuntimeError('synthetic-secret-driver-error')
        if sql=='SHOW transaction_isolation':self.result=('read committed',)
        elif sql=='SELECT clock_timestamp()':self.result=(self.db.clock(),)
        elif sql.startswith('SELECT revision,valid_until,write_enrollment_authorized'):
            self.result=self.db.rows.get(params[0])
        else:raise AssertionError(sql)


@unittest.skipUnless(exchange_fixture.signed.HAS_GOOGLE_AUTH,'Official google-auth required; signatures NOT tested')
class EnrollmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):exchange_fixture.WriteExchangeTests.setUpClass()
    def setUp(self):
        self.e=exchange_fixture.WriteExchangeTests();self.e.setUp();self.addCleanup(self.e.doCleanups)
        self.clock=Mock(side_effect=lambda:self.e.now);self.cipher=EnvelopeCipher(FixtureKeys())
        self.idb=intent_fixture.Database(lambda:self.e.now)
        self.vdb=vault_fixture.Database(lambda:self.e.now)
        self.pdb=PolicyDatabase(lambda:self.e.now)
        self.intents=PostgresWriteOAuthIntentStore(self.idb.connect,self.cipher,index_key=b'i'*32,clock=self.clock)
        self.vault=PostgresWriteCredentialVault(self.vdb.connect,self.cipher,index_key=b'i'*32,clock=self.clock)
        self.policy=PostgresWritePolicyRepository(self.pdb.connect,self.cipher,index_key=b'i'*32,clock=self.clock)
        self.reference='synthetic-enrollment-reference'
        self.scope=CalendarScope(self.e.ctx.calendar_id,'professional','unit')
        self.record=AuthenticatedOperatorSession(self.e.ctx,self.e.now,False,True)
        self.sessions=Mock(side_effect=lambda _:self.record)
        self.resolver=GoogleOAuthOperatorSessionResolver(origin='https://nexus.example.invalid',
            load_session_by_digest=self.sessions,clock=self.clock)
        self.data=dict(operator_id=self.e.ctx.operator_id,clinic_id=self.e.ctx.clinic_id,
            calendar_id=self.e.ctx.calendar_id,google_account=self.e.ctx.expected_google_account,
            professional_id='professional',unit_id='unit',policy_ref='enrollment-policy',consent_ref='admin-reviewed-clinic-consent',
            credential_ref=self.vault.preview_credential_reference(self.e.ctx,enrollment_reference=self.reference))
        self.locator=_digest(b'i'*32,'google-write-policy-binding-v1',list(self.data.values())[:6])
        self.flags=(True,True,False,False,False);self.revision=1;self.seal()
        self.fetches=[];self.after_fetch=lambda:None
        self.flow=Mock(side_effect=self.make_flow)
        self.env={'wsgi.url_scheme':'https','HTTP_HOST':'nexus.example.invalid',
            'HTTP_ORIGIN':'https://nexus.example.invalid','REQUEST_METHOD':'POST',
            'HTTP_COOKIE':COOKIE_NAME+'='+'a'*43,'CONTENT_LENGTH':'0',
            'HTTP_X_CSRF_TOKEN':self.e.ctx.csrf_token}
        self.core=self.build()
    def seal(self):
        envelope=self.cipher.seal('google-write-policy-v1',self.locator,json.dumps(self.data).encode())
        self.pdb.rows[self.locator]=(self.revision,self.e.now+timedelta(minutes=20),*self.flags,False,*envelope)
    def build(self,enabled=True):
        return GoogleWriteEnrollment(resolve_operator=self.resolver,policy_repository=self.policy,
            intent_store=self.intents,credential_vault=self.vault,client=self.e.client,identity_verifier=self.e.verifier,
            flow_factory=self.flow,clock=self.clock,scope=self.scope,enrollment_reference=self.reference,enabled=enabled)
    def begin(self):
        start=self.core.begin(self.env)
        self.params=parse_qs(urlsplit(start.authorization_url).query)
        self.assertEqual('accounts.google.com',urlsplit(start.authorization_url).netloc)
        self.assertNotIn('code_verifier',self.params)
        self.assertNotIn(self.reference,start.authorization_url)
        self.assertEqual([' '.join(WRITE_SCOPES)],self.params['scope'])
        self.assertEqual(['false'],self.params['include_granted_scopes'])
        return start
    def make_flow(self,config,**kwargs):
        self.assertEqual(self.params['state'][0],kwargs['state'])
        self.assertEqual(list(WRITE_SCOPES),kwargs['scopes'])
        nonce=self.params['nonce'][0]
        jwt=self.e.signer.signed(dict(aud=self.e.client.client_id,sub=self.e.ctx.expected_google_account,
            nonce=nonce,at_hash=self.e.signer.b64(sha256(self.e.access.encode()).digest()[:16])))
        credentials=SimpleNamespace(token=self.e.access,refresh_token=self.e.refresh,
            granted_scopes=list(WRITE_SCOPES),expiry=self.e.now+timedelta(hours=1),id_token=jwt)
        def fetch(**params):self.fetches.append(params);self.after_fetch()
        return SimpleNamespace(fetch_token=fetch,credentials=credentials)
    def complete(self):
        return self.core.complete(self.env|{'REQUEST_METHOD':'GET','HTTP_ORIGIN':None},
            urlencode({'state':self.params['state'][0],'code':self.e.code,'scope':' '.join(WRITE_SCOPES)}))
    def test_disabled_before_io_or_randomness(self):
        core=self.build(enabled=False)
        with patch('nexus_adaptacao.google_write_enrollment.secrets.token_urlsafe',side_effect=AssertionError()):
            with self.assertRaises(WriteEnrollmentRejected):core.begin(self.env)
            with self.assertRaises(WriteEnrollmentRejected):core.complete({},'')
        self.clock.assert_not_called();self.sessions.assert_not_called()
        self.assertEqual([],self.idb.calls);self.assertEqual([],self.vdb.calls);self.assertEqual([],self.pdb.calls)
    def test_full_signed_flow_stores_exact_reference_but_never_enables_create(self):
        self.begin();self.assertEqual(1,len(self.idb.rows));self.assertEqual([],self.fetches)
        receipt=self.complete();self.assertTrue(receipt.storage_acknowledged);self.assertFalse(receipt.reconciliation_required)
        self.assertEqual(self.data['credential_ref'],receipt.credential_ref)
        self.assertEqual({},self.idb.rows);self.assertEqual(1,len(self.fetches))
        self.assertEqual(self.e.access,self.vault.load_access_snapshot(self.e.ctx).access_token)
        self.assertFalse(self.policy.load_policy(self.e.ctx,professional_id='professional',unit_id='unit').create_authorized)
        with self.assertRaises(WriteEnrollmentRejected):self.complete()
        self.assertEqual(1,len(self.fetches))
    def test_origin_csrf_enrollment_flags_and_prebound_reference_required(self):
        for change in ({'HTTP_ORIGIN':None},{'HTTP_X_CSRF_TOKEN':'wrong'},{'HTTP_COOKIE':''}):
            with self.assertRaises(WriteEnrollmentRejected):self.core.begin(self.env|change)
        for flags in ((False,True,False,False,False),(True,False,False,False,False),(True,True,True,False,False)):
            self.flags=flags;self.seal()
            with self.assertRaises(WriteEnrollmentRejected):self.core.begin(self.env)
        self.flags=(True,True,False,False,False);self.data['credential_ref']='f'*64;self.seal()
        with self.assertRaises(WriteEnrollmentRejected):self.core.begin(self.env)
        self.assertEqual({},self.idb.rows);self.assertEqual([],self.fetches)
    def test_uncertain_intent_insert_never_returns_url_and_uncertain_claim_never_exchanges(self):
        self.idb.fail_commit=True
        with self.assertRaises(WriteEnrollmentRejected):self.core.begin(self.env)
        self.assertEqual([],self.fetches)
        self.idb.fail_commit=False;self.idb.rows={};self.begin();self.idb.fail_commit=True
        with self.assertRaises(WriteEnrollmentRejected):self.complete()
        self.assertEqual([],self.fetches);self.assertEqual({},self.vdb.tokens)
    def test_durable_policy_revision_change_before_claim_blocks_provider(self):
        self.begin();self.revision=2;self.seal()
        with self.assertRaises(WriteEnrollmentRejected):self.complete()
        self.assertEqual([],self.fetches);self.assertEqual({},self.idb.rows)
    def test_policy_or_session_change_during_exchange_prevents_storage(self):
        self.begin()
        def revoke():self.flags=(True,True,False,False,True);self.seal()
        self.after_fetch=revoke
        with self.assertRaises(WriteEnrollmentRejected):self.complete()
        self.assertEqual(1,len(self.fetches));self.assertEqual({},self.vdb.tokens)
    def test_session_revoked_during_policy_io_prevents_intent_issue(self):
        original=self.policy.load_policy
        def load(*args,**kwargs):
            policy=original(*args,**kwargs)
            self.record=replace(self.record,revoked=True)
            return policy
        with patch.object(self.policy,'load_policy',side_effect=load):
            with self.assertRaises(WriteEnrollmentRejected):self.core.begin(self.env)
        self.assertEqual({},self.idb.rows);self.assertEqual([],self.fetches)

    def test_stale_certificates_before_completion_do_not_consume_claim(self):
        self.begin();self.e.verifier.certificates_valid_until=self.e.now
        with self.assertRaises(WriteEnrollmentRejected):self.complete()
        self.assertEqual(1,len(self.idb.rows));self.assertEqual([],self.fetches)
        with self.assertRaises(WriteEnrollmentRejected):self.core.begin(self.env)
        self.assertEqual(1,len(self.idb.rows))

    def test_certificate_deadline_caps_intent_and_blocks_late_policy_lookup(self):
        self.e.verifier.certificates_valid_until=self.e.now+timedelta(seconds=30)
        start=self.begin();self.assertEqual(self.e.verifier.certificates_valid_until,start.expires_at)
        armed=False
        original=self.policy.load_policy
        def factory(*args,**kwargs):
            nonlocal armed
            flow=self.make_flow(*args,**kwargs);armed=True;return flow
        def load(*args,**kwargs):
            policy=original(*args,**kwargs)
            if armed:self.e.now=self.e.verifier.certificates_valid_until
            return policy
        self.flow.side_effect=factory
        with patch.object(self.policy,'load_policy',side_effect=load):
            with self.assertRaises(WriteEnrollmentRejected):self.complete()
        self.assertEqual([],self.fetches);self.assertEqual({},self.idb.rows)
        self.assertEqual({},self.vdb.tokens)

    def test_policy_lookup_crossing_intent_deadline_never_calls_token_provider(self):
        self.e.ctx=replace(self.e.ctx,expires_at=self.e.now+timedelta(minutes=30))
        self.record=replace(self.record,context=self.e.ctx)
        start=self.begin()
        armed=False
        original=self.policy.load_policy
        def factory(*args,**kwargs):
            nonlocal armed
            flow=self.make_flow(*args,**kwargs)
            armed=True
            return flow
        def load(*args,**kwargs):
            policy=original(*args,**kwargs)
            if armed:self.e.now=start.expires_at
            return policy
        self.flow.side_effect=factory
        with patch.object(self.policy,'load_policy',side_effect=load):
            with self.assertRaises(WriteEnrollmentRejected):self.complete()
        self.assertEqual([],self.fetches)
        self.assertEqual({},self.idb.rows)
        self.assertEqual({},self.vdb.tokens)

    def test_unknown_vault_insert_retains_lock_and_tokens_do_not_escape(self):
        self.begin();self.vdb.fail_commit_at=2
        with self.assertRaisesRegex(WriteEnrollmentRejected,'^WRITE enrollment unavailable; do not retry uncertain operations$'):self.complete()
        self.assertEqual(1,len(self.vdb.tokens));self.assertEqual(1,len(self.vdb.locks))
        self.assertEqual(1,len(self.fetches))
    def test_policy_change_after_known_storage_preserves_ack_truth(self):
        self.begin();original=self.vault.store_verified
        def store(*args,**kwargs):
            receipt=original(*args,**kwargs);self.flags=(True,True,False,False,True);self.seal();return receipt
        with patch.object(self.vault,'store_verified',side_effect=store):receipt=self.complete()
        self.assertTrue(receipt.storage_acknowledged and receipt.reconciliation_required)
        self.assertEqual(1,len(self.vdb.tokens));self.assertEqual(1,len(self.fetches))


if __name__=='__main__':unittest.main()
