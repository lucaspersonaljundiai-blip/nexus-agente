"""Offline READ refresh source/transport/host tests with synthetic secrets.

AEAD is real; PostgreSQL and Google are simulated. No deployment or live grant.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from urllib.parse import parse_qs
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from nexus_adaptacao import google_read_refresh_pg as pg
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, PostgresOAuthStorage
from nexus_adaptacao.google_read_refresh_memory import MemoryReadRefresher, ReadRefreshSource
from nexus_adaptacao.google_host_read_reader import OperatorReadReaderFactory, build_host_reader
from nexus_adaptacao.google_operator_calendar_reader import GoogleOperatorCalendarReader
from nexus_adaptacao.google_read_consent_ui import ReadConsentUI
import test_google_host_read_reader as host_fixture
import test_operator_supervisor_wsgi as supervisor_fixture

NOW=datetime(2026,11,5,12,tzinfo=timezone.utc)
SENSITIVE='synthetic-private-error-do-not-export'


class Keys:
    def active(self): return 'fixture',b'k'*32
    def get(self,key):
        if key != 'fixture': raise ValueError(SENSITIVE)
        return b'k'*32


class Database:
    def __init__(self):
        self.row=None
        self.custody=('nexus_pilot_runtime_v1','nexus_pilot_runtime_v1',False,False,False,False)
        self.enrollment=False;self.fence='CLOSED';self.operations=False
        self.connections=[]
    def connect(self):
        connection=Connection(self)
        self.connections.append(connection)
        return connection


class Connection:
    autocommit=False
    def __init__(self,db):
        self.db=db;self.executions=[];self.rows=[]
        self.committed=self.rolled_back=self.closed=False
    def cursor(self): return self
    def execute(self,sql,params=()):
        self.executions.append((sql,params))
        if sql == pg.CUSTODY:self.rows=[self.db.custody]
        elif sql == pg.SOURCE:
            allowed=not self.db.enrollment and self.db.fence in (None,'CLOSED') and not self.db.operations
            self.rows=[self.db.row] if allowed and self.db.row is not None else []
        else:raise AssertionError('Unexpected SQL')
    def fetchone(self):return self.rows.pop(0) if self.rows else None
    def commit(self):self.committed=True
    def rollback(self):self.rolled_back=True
    def close(self):self.closed=True


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.db=Database();self.now=NOW
        self.binding=VerifiedAccountBinding('clinic','calendar','subject')
        self.cipher=EnvelopeCipher(Keys())
        self.vault=PostgresOAuthStorage(self.db.connect,self.cipher,clock=lambda:self.now,
            index_key=b'i'*32,identity_profile_enabled=True)
        self.source=pg.PostgresReadRefreshSource(self.vault)
        self.data=dict(clinic_id='clinic',calendar_id='calendar',google_account='subject',
            access_token='a'*40,refresh_token='r'*40,
            expires_at=(NOW-timedelta(hours=1)).isoformat(),granted_scopes=[pg.READ,'openid'])
        self.seal()
    def seal(self,raw=None,binding=None):
        self.db.row=self.cipher.seal('tokens',self.vault._binding(binding or self.binding),
            json.dumps(self.data).encode() if raw is None else raw)
    def rejected(self,binding=None):
        with self.assertRaises(PermissionError) as found:self.source(binding or self.binding)
        self.assertEqual(str(found.exception),'READ refresh source unavailable')
        self.assertNotIn(SENSITIVE,repr(found.exception))
    def test_expired_source_is_authenticated_and_exposes_only_redacted_repr(self):
        result=self.source(self.binding)
        self.assertEqual(result.refresh_token,'r'*40)
        self.assertLess(result.credential.expires_at,NOW)
        self.assertEqual(result.credential.granted_scopes,(pg.READ,'openid'))
        self.assertRegex(result.credential.read_envelope_ref,r'^[a-f0-9]{64}$')
        self.assertNotIn('r'*40,repr(result));self.assertNotIn('a'*40,repr(result))
        self.assertNotIn('subject',repr(result))
    def test_calls_are_fresh_select_only_and_no_token_persistence(self):
        one=self.source(self.binding);two=self.source(self.binding)
        self.assertEqual(one.credential.read_envelope_ref,two.credential.read_envelope_ref)
        self.assertEqual(len(self.db.connections),2)
        for connection in self.db.connections:
            self.assertTrue(connection.committed and connection.closed)
            self.assertTrue(all(sql.lstrip().startswith('SELECT ') for sql,_ in connection.executions))
            self.assertNotIn('FOR UPDATE',connection.executions[-1][0])
            self.assertEqual(connection.executions[-1][1],(self.vault._binding(self.binding),))
    def test_source_query_contains_all_three_current_denial_predicates(self):
        self.assertIn('nexus_oauth_v1.enrollment_locks',pg.SOURCE)
        self.assertIn("f.state<>'CLOSED'",pg.SOURCE)
        self.assertIn('nexus_pilot_refresh_v1.operations',pg.SOURCE)
        for setting,value in [('enrollment',True),('fence','UNKNOWN'),('fence','RUNNING'),
                              ('fence','REFRESHING'),('operations',True)]:
            with self.subTest(setting=setting,value=value):
                previous=getattr(self.db,setting);setattr(self.db,setting,value)
                self.rejected();setattr(self.db,setting,previous)
    def test_runtime_owner_membership_and_mutation_privilege_are_denied(self):
        original=self.db.custody
        for index,value in [(0,'admin'),(1,'admin'),(2,True),(3,True),(4,True),(5,True)]:
            with self.subTest(index=index):
                changed=list(original);changed[index]=value;self.db.custody=tuple(changed)
                self.rejected()
                self.assertEqual(len(self.db.connections[-1].executions),1)
                self.assertTrue(self.db.connections[-1].rolled_back)
        self.db.custody=original
    def test_foreign_encrypted_binding_and_wrong_aad_fail(self):
        for key in ('clinic_id','calendar_id','google_account'):
            original=self.data[key];self.data[key]='foreign';self.seal()
            self.rejected();self.data[key]=original
        self.seal(binding=VerifiedAccountBinding('other','calendar','subject'));self.rejected()
    def test_tamper_duplicate_json_extra_fields_and_scope_change_fail(self):
        key,nonce,cipher=self.db.row
        self.db.row=(key,nonce,bytes([cipher[0]^1])+cipher[1:]);self.rejected()
        raw=json.dumps(self.data)[:-1]+',"refresh_token":"'+'r'*40+'"}'
        self.seal(raw.encode());self.rejected()
        self.data['extra']=True;self.seal();self.rejected();del self.data['extra']
        self.data['granted_scopes']=[pg.READ,'openid','write'];self.seal();self.rejected()
    def test_naive_expiry_and_malformed_tokens_fail(self):
        for key,value in [('expires_at',NOW.replace(tzinfo=None).isoformat()),
                          ('access_token','short'),('refresh_token','r'*39+'\n')]:
            original=self.data[key];self.data[key]=value;self.seal();self.rejected();self.data[key]=original
    def test_envelope_replacement_changes_reference_even_if_payload_equal(self):
        first=self.source(self.binding);self.seal();second=self.source(self.binding)
        self.assertNotEqual(first.credential.read_envelope_ref,second.credential.read_envelope_ref)
    def test_configuration_is_explicit_and_invalid_binding_never_connects(self):
        with self.assertRaises(ValueError):pg.PostgresReadRefreshSource(object())
        self.vault.identity_profile_enabled=False
        with self.assertRaises(ValueError):pg.PostgresReadRefreshSource(self.vault)
        self.vault.identity_profile_enabled=True
        with self.assertRaises(PermissionError):self.source({'clinic_id':'clinic'})
        self.assertFalse(self.db.connections)


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.guard=Mock()
        self.exchange=pg.GoogleReadTokenExchange(client_id='fixture.apps.googleusercontent.com',
            client_secret='synthetic-secret',guard=self.guard)
        self.response=Mock(status=200)
        self.response.__enter__=Mock(return_value=self.response)
        self.response.__exit__=Mock(return_value=False)
        self.payload={'access_token':'n'*40,'token_type':'Bearer','expires_in':3600,'scope':pg.READ+' openid'}
        self.response.read.return_value=json.dumps(self.payload).encode()
        self.opener=Mock();self.opener.open.return_value=self.response
    def test_one_fixed_https_post_uses_existing_grant_with_no_scope_or_redirect(self):
        with patch.object(pg,'build_opener',return_value=self.opener) as build:
            self.assertEqual(self.exchange(refresh_token='r'*40),self.payload)
        self.opener.open.assert_called_once();request=self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url,'https://oauth2.googleapis.com/token')
        self.assertEqual(request.get_method(),'POST');self.assertEqual(self.opener.open.call_args.kwargs,{'timeout':10})
        self.assertEqual(parse_qs(request.data.decode()),{'client_id':['fixture.apps.googleusercontent.com'],
            'client_secret':['synthetic-secret'],'grant_type':['refresh_token'],'refresh_token':['r'*40]})
        proxy,redirect=build.call_args.args
        self.assertEqual(proxy.proxies,{})
        self.assertIsNone(redirect.redirect_request(None,None,302,None,None,'https://foreign.invalid'))
        self.response.read.assert_called_once_with(65537);self.guard.assert_called_once()
        self.assertNotIn('synthetic-secret',repr(self.exchange))
    def rejected(self):
        with patch.object(pg,'build_opener',return_value=self.opener):
            with self.assertRaises(PermissionError) as found:self.exchange(refresh_token='r'*40)
        self.assertEqual(str(found.exception),'Google READ refresh unavailable')
        self.assertNotIn(SENSITIVE,repr(found.exception))
    def test_transport_failure_is_sanitized_and_never_retried(self):
        self.opener.open.side_effect=TimeoutError(SENSITIVE)
        self.rejected();self.opener.open.assert_called_once()
    def test_non_success_and_oversized_response_are_rejected(self):
        self.response.status=302;self.rejected();self.response.read.assert_not_called()
        self.response.status=200;self.response.read.return_value=b'x'*65537;self.rejected()
    def test_duplicate_json_and_non_object_fail(self):
        for raw in (b'{"access_token":"one","access_token":"two"}',b'[]',b'invalid'):
            with self.subTest(raw=raw):self.response.read.return_value=raw;self.rejected()
    def test_guard_and_bad_token_prevent_http(self):
        self.guard.side_effect=PermissionError(SENSITIVE)
        self.rejected();self.opener.open.assert_not_called()
        self.guard.side_effect=None
        with patch.object(pg,'build_opener',return_value=self.opener):
            with self.assertRaises(PermissionError):self.exchange(refresh_token='short')
        self.opener.open.assert_not_called()
    def test_post_http_guard_is_deferred_until_wrapper_retains_rotation(self):
        rotated=dict(self.payload,refresh_token='rotated-'+'r'*40)
        self.response.read.return_value=json.dumps(rotated).encode()
        self.guard.side_effect=[None,PermissionError(SENSITIVE)]
        with patch.object(pg,'build_opener',return_value=self.opener):
            self.assertEqual(self.exchange(refresh_token='r'*40),rotated)
        self.opener.open.assert_called_once();self.guard.assert_called_once()


class ReaderIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=host_fixture.HostReadTests();self.fixture.setUp()
        fixture=self.fixture
        self.credential=replace(fixture.credential,expires_at=fixture.now-timedelta(hours=1),read_envelope_ref='a'*64)
        self.source=ReadRefreshSource(self.credential,'r'*40)
        self.loader=Mock(side_effect=lambda binding:self.source)
        self.exchange=Mock(return_value={'access_token':'n'*40,'token_type':'Bearer','expires_in':3600,
                                       'scope':pg.READ+' openid'})
        self.refresher=MemoryReadRefresher(load_source=self.loader,exchange=self.exchange,
            clock=lambda:fixture.now,enabled=True)
        self.reader=GoogleOperatorCalendarReader(resolve_operator=fixture.resolve,
            load_read_policy=fixture.load_policy,load_credential=Mock(side_effect=AssertionError('legacy vault')),
            page_loader=fixture.page,clock=lambda:fixture.now,enabled=True,read_refresher=self.refresher)
        fixture.ui=ReadConsentUI(fixture.oauth,reader=self.reader)
    def test_expired_source_refreshes_once_and_two_ui_reads_use_cached_access(self):
        self.fixture.pages=[{'items':[]},{'items':[]}]
        for _ in range(2):
            result=self.fixture.call();self.assertEqual(result['status'],200)
            self.assertTrue(result['body']['read_confirmed']);self.assertFalse(result['body']['availability_confirmed'])
        self.exchange.assert_called_once();self.assertEqual(self.fixture.page.call_count,2)
        self.assertGreaterEqual(self.loader.call_count,8)
    def test_policy_revoked_during_exchange_blocks_calendar_and_repeat(self):
        def exchange(**kwargs):
            self.fixture.policy=replace(self.fixture.policy,revoked=True,permission_version='2')
            return self.exchange.return_value
        self.exchange.side_effect=exchange
        self.assertEqual(self.fixture.call()['status'],503);self.fixture.page.assert_not_called()
        self.assertEqual(self.fixture.call()['status'],503);self.exchange.assert_called_once()
    def test_config_revoked_during_post_retains_rotation_and_never_reads_calendar(self):
        configuration={'revoked':False}
        rotated='rotated-'+'r'*40
        def guard():
            if configuration['revoked']:raise PermissionError(SENSITIVE)
        transport=pg.GoogleReadTokenExchange(client_id='fixture.apps.googleusercontent.com',
            client_secret='synthetic-secret',guard=guard)
        response=Mock(status=200)
        response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        def body(limit):
            configuration['revoked']=True
            return json.dumps(dict(self.exchange.return_value,refresh_token=rotated)).encode()
        response.read.side_effect=body
        opener=Mock();opener.open.return_value=response
        self.refresher._exchange=transport
        with patch.object(pg,'build_opener',return_value=opener):
            result=self.fixture.call()
            self.assertEqual(result['status'],503);self.assertFalse(result['body']['read_confirmed'])
            self.assertNotIn(rotated,repr(result));self.fixture.page.assert_not_called()
            entry=next(iter(self.refresher._entries.values()))
            self.assertEqual(entry.held,'refresh_rotated')
            self.assertEqual(entry.rotated_refresh_token,rotated)
            # Restoring a host guard cannot erase the uncertain source hold.
            configuration['revoked']=False
            self.assertEqual(self.fixture.call()['status'],503)
        opener.open.assert_called_once();self.fixture.page.assert_not_called()
    def test_revoked_policy_cannot_reuse_cached_access(self):
        self.fixture.pages=[{'items':[]}];self.assertEqual(self.fixture.call()['status'],200)
        self.fixture.policy=replace(self.fixture.policy,paused=True,permission_version='2')
        result=self.fixture.call();self.assertEqual(result['status'],503)
        self.assertNotIn('busy_count',result['body']);self.exchange.assert_called_once()
        self.assertEqual(self.fixture.page.call_count,1)
    def test_source_rotation_during_page_discards_partial_result(self):
        def page(*args):
            self.source=ReadRefreshSource(replace(self.credential,read_envelope_ref='b'*64),'r'*40)
            return {'items':[],'nextPageToken':'next'}
        self.fixture.page.side_effect=page
        result=self.fixture.call();self.assertEqual(result['status'],503)
        self.assertFalse(result['body']['read_confirmed']);self.assertNotIn('busy_count',result['body'])
        self.assertEqual(self.fixture.page.call_count,1)
    def test_session_revoked_during_page_discards_partial_result(self):
        def page(*args):
            self.fixture.record=replace(self.fixture.record,revoked=True)
            return {'items':[],'nextPageToken':'next'}
        self.fixture.page.side_effect=page
        self.assertEqual(self.fixture.call()['status'],503);self.assertEqual(self.fixture.page.call_count,1)


class FactoryAndProfileTests(unittest.TestCase):
    def setUp(self):
        self.fixture=host_fixture.HostReadTests();self.fixture.setUp()
        self.connect=Mock(side_effect=AssertionError('no DB during construction'))
        self.vault=PostgresOAuthStorage(self.connect,EnvelopeCipher(Keys()),clock=lambda:NOW,
            index_key=b'i'*32,identity_profile_enabled=True)
        self.oauth=SimpleNamespace(enabled=True,identity_profile_enabled=True,vault=self.vault,
            resolve_operator=self.fixture.resolve,clock=lambda:NOW)
        self.guard=Mock();self.exchange=Mock(side_effect=AssertionError('no provider during construction'))
        self.factory=OperatorReadReaderFactory(page_loader=self.fixture.page,exchange=self.exchange,guard=self.guard)
    def test_same_backend_shares_reader_and_refresher_without_io(self):
        one=self.factory(self.oauth);two=self.factory(self.oauth)
        self.assertIs(one,two);self.assertIs(one._refresher,two._refresher)
        self.connect.assert_not_called();self.exchange.assert_not_called()
        self.assertEqual(self.guard.call_count,2)
    def test_backend_renewal_preserves_refresher_and_uncertain_hold(self):
        old=replace(self.fixture.credential,expires_at=NOW-timedelta(hours=1),read_envelope_ref='a'*64)
        source=ReadRefreshSource(old,'r'*40)
        loader=Mock(return_value=source)
        binding=VerifiedAccountBinding(old.clinic_id,old.calendar_id,old.google_account)
        with patch.object(pg,'PostgresReadRefreshSource',return_value=loader):
            first=self.factory(self.oauth)
        with self.assertRaises(PermissionError):first._refresher.load(binding,authorize=lambda:True)
        renewed=SimpleNamespace(**vars(self.oauth))
        second=self.factory(renewed)
        self.assertIsNot(first,second)
        self.assertIs(first._refresher,second._refresher)
        with self.assertRaises(PermissionError):second._refresher.load(binding,authorize=lambda:True)
        self.exchange.assert_called_once()
        self.connect.assert_not_called()
    def test_ordinary_pilot_reader_remains_without_refresher(self):
        refreshed=self.factory(self.oauth)
        ordinary=build_host_reader(oauth=self.oauth,page_loader=self.fixture.page,enabled=True)
        self.assertIsNotNone(refreshed._refresher);self.assertIsNone(ordinary._refresher)
        self.connect.assert_not_called();self.exchange.assert_not_called()
    def test_factory_rejects_configuration_change_before_reusing_cache(self):
        self.factory(self.oauth);self.guard.side_effect=PermissionError(SENSITIVE)
        with self.assertRaises(PermissionError):self.factory(self.oauth)
        self.connect.assert_not_called();self.exchange.assert_not_called()
    def compose_until_runtime(self,read_flag,pilot_flag=None):
        fixture=supervisor_fixture.Tests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        env=fixture.env;env[supervisor_fixture.w.READ_REFRESH_SETTING]=read_flag
        if pilot_flag is not None:env[supervisor_fixture.w.REFRESH_SETTING]=pilot_flag
        sentinel=RuntimeError('stop before backend construction')
        with patch.object(supervisor_fixture.w,'GoogleIntegrationRuntime') as runtime:
            runtime.return_value.backend.side_effect=sentinel
            with self.assertRaises((ValueError,RuntimeError)) as found:
                fixture.app._compose(fixture.request,env,fixture.app._snapshot()[1])
        fixture.connect.assert_not_called();fixture.page.assert_not_called()
        return runtime,found.exception
    def test_invalid_or_conflicting_flags_reject_before_runtime(self):
        for flag,pilot in [('yes',None),('2',None),('1','1'),('1','bad')]:
            with self.subTest(flag=flag,pilot=pilot):
                runtime,error=self.compose_until_runtime(flag,pilot)
                runtime.assert_not_called();self.assertIsInstance(error,ValueError)
    def test_enabled_flag_wires_only_operator_factory_without_network(self):
        runtime,error=self.compose_until_runtime('1','0')
        runtime.assert_called_once()
        self.assertIs(type(runtime.call_args.kwargs['read_reader_factory']),OperatorReadReaderFactory)
        self.assertEqual(str(error),'stop before backend construction')
    def test_disabled_profile_keeps_existing_factory(self):
        for flag in (None,'','0'):
            with self.subTest(flag=flag):
                runtime,error=self.compose_until_runtime(flag)
                runtime.assert_called_once()
                self.assertIsNot(type(runtime.call_args.kwargs['read_reader_factory']),OperatorReadReaderFactory)
                self.assertEqual(str(error),'stop before backend construction')


if __name__=='__main__':unittest.main()
