"""Synthetic DBAPI/provider only; no PostgreSQL, Google or operational consent."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json
import http.client
import os
from pathlib import Path
import tempfile
import urllib.request
import unittest
from unittest.mock import Mock,patch
from urllib.parse import parse_qs
import test_google_oauth_write_vault_pg as vf
import test_google_create_authorization as pf
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver,AuthenticatedOperatorSession,COOKIE_NAME
from nexus_adaptacao.google_oauth_official_exchange import GoogleWebClientSecret
from nexus_adaptacao.google_oauth_pg_storage import _digest
from nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
from nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
from nexus_adaptacao.google_oauth_write_refresh import GoogleWriteCredentialRefresh,WriteRefreshRejected,bounded_refresh_post


class Connection(vf.Connection):
    def execute(self,sql,params=()):
        if sql.startswith('INSERT INTO nexus_google_write_oauth_v1.credential_locks') and 'SELECT binding_hash' in sql:
            self.db.calls.append((sql,params));self.result=None
            owner,binding,*row=params
            if binding not in self.locks and self.tokens.get(binding)==tuple(row):
                self.locks[binding]=owner;self.result=(binding,)
        elif sql.startswith('UPDATE nexus_google_write_oauth_v1.credentials'):
            self.db.calls.append((sql,params));self.result=None
            key,nonce,cipher,binding,*remaining=params
            row=tuple(remaining[:5]);again,owner=remaining[5:]
            assert binding==again
            if self.tokens.get(binding)==row and self.locks.get(binding)==owner:
                self.tokens[binding]=(*row[:2],key,nonce,cipher);self.result=(row[0],)
        else:super().execute(sql,params)


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.v=vf.WriteVaultTests();self.v.setUp();self.addCleanup(self.v.doCleanups)
        self.v.db.connect=lambda:Connection(self.v.db)
        self.v.vault._db._connect=self.v.db.connect
        self.client=GoogleWebClientSecret('original.apps.googleusercontent.com','synthetic-client-secret',
            'https://nexus.example.invalid/operator/calendar/write/callback')
        self.v.tokens=replace(self.v.tokens,oauth_client_id=self.client.client_id)
        self.receipt=self.v.store();self.v.now+=timedelta(minutes=56)
        self.db=pf.PolicyDatabase(lambda:self.v.now)
        self.repo=PostgresWritePolicyRepository(self.db.connect,self.v.cipher,index_key=b'i'*32,clock=lambda:self.v.now)
        c=self.v.ctx;self.binding=(c.operator_id,c.clinic_id,c.calendar_id,c.expected_google_account)
        self.scope=CalendarScope(c.calendar_id,'professional','unit')
        self.data=dict(operator_id=c.operator_id,clinic_id=c.clinic_id,calendar_id=c.calendar_id,
            google_account=c.expected_google_account,professional_id='professional',unit_id='unit',
            policy_ref='policy',consent_ref='consent',credential_ref=self.receipt.credential_ref)
        self.locator=_digest(b'i'*32,'google-write-policy-binding-v1',list(self.data.values())[:6])
        self.seal()
        self.record=AuthenticatedOperatorSession(c,self.v.now,False,True)
        self.sessions=Mock(side_effect=lambda _:self.record)
        self.resolver=GoogleOAuthOperatorSessionResolver(origin='https://nexus.example.invalid',
            load_session_by_digest=self.sessions,clock=lambda:self.v.now)
        self.env={'wsgi.url_scheme':'https','HTTP_HOST':'nexus.example.invalid',
            'HTTP_COOKIE':COOKIE_NAME+'='+'a'*43}
        self.calls=[];self.answer=dict(access_token='synthetic-new-access-'+'a'*40,
            expires_in=3600,token_type='Bearer')
        self.post=Mock(side_effect=self.provider)
    def seal(self,refresh=True):
        envelope=self.v.cipher.seal('google-write-policy-v1',self.locator,json.dumps(self.data).encode())
        self.db.rows[self.locator]=(1,self.v.now+timedelta(minutes=20),False,True,False,False,False,refresh,*envelope)
    def provider(self,body):
        self.assertEqual(1,len(self.v.db.locks));self.calls.append(parse_qs(body.decode()))
        return json.dumps(self.answer).encode()
    def build(self,enabled=True):
        return GoogleWriteCredentialRefresh(resolve_operator=self.resolver,policy_repository=self.repo,
            credential_vault=self.v.vault,client=self.client,scope=self.scope,expected_binding=self.binding,
            clock=lambda:self.v.now,post=self.post,enabled=enabled)
    def run_refresh(self):return self.build().refresh(self.env)
    def denied(self):
        with self.assertRaisesRegex(WriteRefreshRejected,'^WRITE refresh unavailable; reconcile before retry$') as error:
            self.run_refresh()
        self.assertTrue(error.exception.__suppress_context__)
    def payload(self):
        binding=self.v.vault._binding(self.v.ctx);row=self.v.db.tokens[binding]
        return json.loads(self.v.cipher.open('google-write-credential-v1',binding+row[0],row[2:]))
    def test_default_off_before_io_and_independent_policy(self):
        before=len(self.v.db.calls)
        with self.assertRaises(WriteRefreshRejected):self.build(False).refresh({})
        self.assertEqual(before,len(self.v.db.calls));self.assertEqual([],self.db.calls);self.sessions.assert_not_called()
        self.seal(refresh=False);self.denied();self.post.assert_not_called();self.assertEqual({},self.v.db.locks)
    def test_success_exact_scope_optional_id_ignored_same_reference_no_authority(self):
        self.answer['id_token']='not-used-as-identity-proof'
        receipt=self.run_refresh()
        self.assertEqual(self.receipt.credential_ref,receipt.credential_ref)
        self.assertTrue(receipt.storage_acknowledged);self.assertFalse(receipt.reconciliation_required)
        self.assertEqual(self.answer['access_token'],self.v.load().access_token)
        self.assertEqual(self.v.tokens.refresh_token,self.payload()['refresh_token'])
        self.assertEqual([' '.join(WRITE_SCOPES)],self.calls[0]['scope'])
        self.assertEqual([self.client.client_id],self.calls[0]['client_id'])
        self.assertFalse(self.repo.load_policy(self.v.ctx,professional_id='professional',unit_id='unit').create_authorized)
        self.assertNotIn(self.answer['access_token'],repr(receipt));self.assertEqual(1,self.post.call_count)
    def test_replacement_refresh_and_present_exact_scope(self):
        self.answer.update(refresh_token='synthetic-rotated-'+'r'*40,scope=' '.join(reversed(WRITE_SCOPES)))
        self.run_refresh();self.assertEqual(self.answer['refresh_token'],self.payload()['refresh_token'])
    def test_legacy_original_client_missing_or_mismatch_denied_before_lock(self):
        binding=self.v.vault._binding(self.v.ctx);row=self.v.db.tokens[binding];original=self.payload()
        for client in (None,'wrong-client'):
            data=dict(original)
            if client is None:del data['oauth_client_id']
            else:data['oauth_client_id']=client
            env=self.v.cipher.seal('google-write-credential-v1',binding+row[0],json.dumps(data).encode())
            self.v.db.tokens[binding]=(*row[:2],*env)
            self.denied();self.assertEqual({},self.v.db.locks)
        self.post.assert_not_called()
    def test_unknown_lock_commit_prevents_provider_and_retains_lock(self):
        # unlocked SELECT commits first, lock acquisition second
        self.v.db.fail_commit_at=self.v.db.commits+2
        self.denied();self.post.assert_not_called();self.assertEqual(1,len(self.v.db.locks))
    def test_unknown_provider_no_retry_and_no_rotation(self):
        before=deepcopy(self.v.db.tokens)
        self.post.side_effect=TimeoutError('synthetic-secret')
        self.denied();self.denied()
        self.assertEqual(1,self.post.call_count);self.assertEqual(before,self.v.db.tokens)
        self.assertEqual(1,len(self.v.db.locks))
    def test_wrong_scope_or_duplicate_scope_and_invalid_expiry_retain_lock(self):
        original=dict(self.answer)
        for change in ({'scope':'openid'}, {'scope':' '.join(WRITE_SCOPES)+' openid'},
                       {'scope':'https://www.googleapis.com/auth/calendar openid'}, {'expires_in':True}):
            with self.subTest(change=change):
                self.v.db.locks={};self.answer=original|change;self.denied()
                self.assertEqual(1,len(self.v.db.locks))
    def test_unknown_cas_commit_never_retry_or_unlock(self):
        self.v.db.fail_commit_at=self.v.db.commits+3
        self.denied();self.assertEqual(1,len(self.v.db.locks))
        self.assertEqual(self.answer['access_token'],self.payload()['access_token'])
        self.denied();self.assertEqual(1,self.post.call_count)
    def test_known_cas_ack_unlock_failure_truthful(self):
        self.v.db.fail_unlock=True
        receipt=self.run_refresh()
        self.assertTrue(receipt.storage_acknowledged and receipt.reconciliation_required)
        self.assertEqual(1,len(self.v.db.locks))
    def test_policy_change_after_provider_no_cas(self):
        before=deepcopy(self.v.db.tokens)
        def post(body):
            answer=self.provider(body);self.seal(refresh=False);return answer
        self.post.side_effect=post;self.denied()
        self.assertEqual(before,self.v.db.tokens);self.assertEqual(1,len(self.v.db.locks))
    def test_deadline_crossed_by_policy_io_before_provider(self):
        original=self.repo.load_policy;count=0
        def load(*args,**kwargs):
            nonlocal count
            value=original(*args,**kwargs);count+=1
            if count==3:self.v.now+=timedelta(seconds=30)
            return value
        self.repo.load_policy=load;self.denied()
        self.post.assert_not_called();self.assertEqual(1,len(self.v.db.locks))
    def test_conservative_expiry_and_clock_rollback(self):
        started=self.v.now
        def post(body):
            answer=self.provider(body);self.v.now+=timedelta(seconds=9);return answer
        self.post.side_effect=post;self.run_refresh()
        self.assertEqual((started+timedelta(seconds=3600)).isoformat(),self.payload()['expires_at'])
        self.v.now+=timedelta(minutes=56);self.seal()
        def rollback(body):
            answer=self.provider(body);self.v.now-=timedelta(seconds=1);return answer
        self.post.side_effect=rollback;self.denied();self.assertEqual(1,len(self.v.db.locks))
    def test_concurrent_ciphertext_change_blocks_cas_without_overwrite(self):
        binding=self.v.vault._binding(self.v.ctx)
        def post(body):
            answer=self.provider(body);row=self.v.db.tokens[binding]
            self.v.db.tokens[binding]=(*row[:-1],b'concurrent-change');return answer
        self.post.side_effect=post;self.denied()
        self.assertEqual(b'concurrent-change',self.v.db.tokens[binding][-1])
        self.assertEqual(1,len(self.v.db.locks))
    def test_duplicate_json_and_provider_failure_never_echo_secrets(self):
        self.post.side_effect=lambda _:b'{"access_token":"synthetic-secret","access_token":"duplicate"}'
        self.denied();self.assertEqual(1,len(self.v.db.locks))

    def test_fixed_transport_no_redirect_retry_and_bounded_response(self):
        response=Mock(status=200);response.read.return_value=b'{}'
        response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        opener=Mock();opener.open.return_value=response
        with patch('nexus_adaptacao.google_oauth_write_refresh.urllib.request.build_opener',return_value=opener):
            self.assertEqual(b'{}',bounded_refresh_post(b'synthetic'))
        request=opener.open.call_args.args[0]
        self.assertEqual('https://oauth2.googleapis.com/token',request.full_url)
        self.assertEqual('POST',request.method);self.assertEqual({'timeout':10},opener.open.call_args.kwargs)
        response.read.assert_called_once_with(32769);opener.open.assert_called_once()

    def test_transport_ignores_ambient_proxy_debug_and_tls_keylog(self):
        original=urllib.request.build_opener;captured=[]
        def build(*handlers):
            opener=original(*handlers);captured.append(opener)
            opener.open=Mock(side_effect=OSError('synthetic transport failure'))
            return opener
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'must-not-exist'
            with patch.dict(os.environ,{'HTTPS_PROXY':'http://proxy.invalid:1234',
                    'SSLKEYLOGFILE':str(path)}), patch.object(http.client.HTTPConnection,'debuglevel',1), \
                    patch('nexus_adaptacao.google_oauth_write_refresh.urllib.request.build_opener',side_effect=build):
                with self.assertRaises(WriteRefreshRejected):bounded_refresh_post(b'synthetic-secret')
            self.assertFalse(path.exists())
        handlers=captured[0].handlers
        self.assertFalse(any(isinstance(h,urllib.request.ProxyHandler) and h.proxies for h in handlers))
        https=next(h for h in handlers if isinstance(h,urllib.request.HTTPSHandler))
        self.assertEqual(0,https._debuglevel);self.assertIsNone(https._context.keylog_filename)
        self.assertTrue(https._context.check_hostname)
        captured[0].open.assert_called_once()
