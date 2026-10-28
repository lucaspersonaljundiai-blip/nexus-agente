"""Synthetic AES-GCM/DBAPI transaction model; NOT PostgreSQL engine evidence."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import Mock, patch
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_adaptacao.google_oauth_write_exchange import ClaimedWriteOAuthIntent, WRITE_SCOPES, WRITE_PURPOSE
from nexus_adaptacao.google_oauth_write_intents_pg import PostgresWriteOAuthIntentStore, WriteIntentStorageRejected
from test_google_oauth_pg_storage import FixtureKeys


class Database:
    def __init__(self,clock):
        self.clock=clock;self.rows={};self.calls=[];self.commits=0;self.fail_commit=False
        self.isolation='read committed';self.fail_query=False
    def connect(self):return Connection(self)


class Connection:
    autocommit=False
    def __init__(self,db):self.db=db;self.rows=deepcopy(db.rows);self.result=None
    def cursor(self):return self
    def close(self):pass
    def rollback(self):pass
    def commit(self):
        self.db.rows=self.rows;self.db.commits+=1
        if self.db.fail_commit:raise RuntimeError('synthetic-secret-commit-error')
    def fetchone(self):return self.result
    def execute(self,sql,params=()):
        self.db.calls.append((sql,params));self.result=None
        if self.db.fail_query:raise RuntimeError('synthetic-secret-query-error')
        if sql=='SHOW transaction_isolation':self.result=(self.db.isolation,)
        elif sql=='SELECT clock_timestamp()':self.result=(self.db.clock(),)
        elif sql.startswith('INSERT INTO nexus_google_write_oauth_v1.intents'):
            key,owner,expiry,*envelope=params
            if key in self.rows:raise ValueError('duplicate')
            self.rows[key]=(owner,expiry,*envelope)
        elif sql.startswith('DELETE FROM nexus_google_write_oauth_v1.intents'):
            key,owner=params;row=self.rows.get(key)
            if row and row[0]==owner:self.result=self.rows.pop(key)[1:]
        else:raise AssertionError(sql)


class WriteIntentTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket',side_effect=AssertionError('Network forbidden')).start()
        self.now=datetime(2026,10,24,12,tzinfo=timezone.utc)
        self.ctx=OperatorContext('s'*48,'operator','clinic','calendar@example.invalid',
            'synthetic-subject','c'*48,self.now+timedelta(minutes=10))
        self.intent=ClaimedWriteOAuthIntent(self.ctx,'s'*43,'v'*64,'n'*43,
            'synthetic.apps.googleusercontent.com','https://nexus.example.invalid/write/callback',
            self.now+timedelta(minutes=5),WRITE_SCOPES,WRITE_PURPOSE)
        self.db=Database(lambda:self.now)
        self.cipher=EnvelopeCipher(FixtureKeys())
        self.store=PostgresWriteOAuthIntentStore(self.db.connect,self.cipher,index_key=b'i'*32,clock=lambda:self.now)
    def claim(self,**changes):
        return self.store.claim_write_intent(**(dict(state=self.intent.state,context=self.ctx,
            now=self.now,purpose=WRITE_PURPOSE)|changes))
    def test_constructor_no_io_and_exact_roundtrip_consumes_once(self):
        self.assertEqual([],self.db.calls);self.store.store_intent(self.intent)
        self.assertNotIn(self.intent.pkce_verifier.encode(),next(iter(self.db.rows.values()))[-1])
        self.assertEqual(self.intent,self.claim());self.assertEqual({},self.db.rows)
        with self.assertRaises(WriteIntentStorageRejected):self.claim()
        self.assertTrue(all('nexus_oauth_v1.' not in sql for sql,_ in self.db.calls))
    def test_foreign_full_context_and_purpose_cannot_burn(self):
        self.store.store_intent(self.intent)
        for field in ('session_id','operator_id','clinic_id','calendar_id','expected_google_account','csrf_token'):
            with self.assertRaises(WriteIntentStorageRejected):
                self.claim(context=replace(self.ctx,**{field:'foreign'*8}))
            self.assertEqual(1,len(self.db.rows))
        with self.assertRaises(WriteIntentStorageRejected):self.claim(purpose='readonly')
        self.assertEqual(self.intent,self.claim())
    def test_bound_expired_and_tampered_records_are_burned(self):
        self.store.store_intent(self.intent);self.now=self.intent.expires_at
        with self.assertRaises(WriteIntentStorageRejected):self.claim()
        self.assertEqual({},self.db.rows)
        self.now-=timedelta(minutes=5);self.store.store_intent(self.intent)
        key=next(iter(self.db.rows));row=list(self.db.rows[key]);row[-1]=b'tampered';self.db.rows[key]=tuple(row)
        with self.assertRaises(WriteIntentStorageRejected):self.claim()
        self.assertEqual({},self.db.rows)
    def test_commit_ack_before_decrypt_and_unknown_commit_returns_nothing(self):
        self.store.store_intent(self.intent)
        original=EnvelopeCipher.open
        def opened(cipher,*args):
            self.assertEqual(2,self.db.commits);self.assertEqual({},self.db.rows)
            return original(cipher,*args)
        with patch.object(EnvelopeCipher,'open',opened):self.claim()
        self.store.store_intent(self.intent);self.db.fail_commit=True
        with patch.object(EnvelopeCipher,'open',side_effect=AssertionError('must not decrypt')) as decrypt:
            with self.assertRaisesRegex(WriteIntentStorageRejected,'^WRITE intent unavailable; reconcile uncertain claims$'):self.claim()
            decrypt.assert_not_called()
        self.assertEqual({},self.db.rows)
    def test_insert_only_and_readonly_profile_rejected(self):
        self.store.store_intent(self.intent)
        with self.assertRaises(WriteIntentStorageRejected):self.store.store_intent(self.intent)
        for change in ({'purpose':'readonly'},{'scopes':(WRITE_SCOPES[0]+'.readonly','openid')},
                       {'expires_at':self.now+timedelta(hours=1)},{'pkce_verifier':'short'}):
            with self.assertRaises(WriteIntentStorageRejected):self.store.store_intent(replace(self.intent,**change))
    def test_noncurrent_isolation_and_driver_failure_fail_closed(self):
        self.store.store_intent(self.intent)
        self.db.isolation='repeatable read'
        with self.assertRaises(WriteIntentStorageRejected):self.claim()
        self.assertEqual(1,len(self.db.rows))
        self.db.isolation='read committed';self.db.fail_query=True
        with self.assertRaises(WriteIntentStorageRejected):self.claim()
    def test_uncertain_durable_claim_prevents_exchange_core_provider_call(self):
        from urllib.parse import urlencode
        from nexus_adaptacao.google_oauth_identity import GoogleIdentityVerifier
        from nexus_adaptacao.google_oauth_official_exchange import GoogleWebClientSecret
        from nexus_adaptacao.google_oauth_write_exchange import exchange_and_verify_write_code, WriteExchangeRejected
        self.store.store_intent(self.intent);self.db.fail_commit=True
        provider=Mock(side_effect=AssertionError('Provider must not run'))
        verifier=GoogleIdentityVerifier(client_id=self.intent.client_id,
            certificates={'fixture':'not-a-certificate-but-never-used-'+'x'*32},
            certificates_valid_until=self.ctx.expires_at,allowlist=frozenset())
        with self.assertRaises(WriteExchangeRejected):
            exchange_and_verify_write_code(context=self.ctx,
                raw_callback_query=urlencode({'state':self.intent.state,'code':'synthetic-code-1234567890'}),
                client=GoogleWebClientSecret(self.intent.client_id,'synthetic-secret',self.intent.redirect_uri),
                identity_verifier=verifier,claim_write_intent=self.store.claim_write_intent,
                flow_factory=provider,clock=lambda:self.now,enabled=True)
        provider.assert_not_called();self.assertEqual({},self.db.rows)

    def test_late_ack_fails_closed(self):
        self.store.store_intent(self.intent)
        before=self.now
        times=iter([before,self.intent.expires_at])
        self.store._clock=lambda:next(times)
        with self.assertRaises(WriteIntentStorageRejected):self.claim()
        self.assertEqual({},self.db.rows)


if __name__=='__main__':unittest.main()
