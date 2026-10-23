"""Offline runtime wiring only; no provider, database, keys or grants created."""
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
import unittest
from unittest.mock import Mock,patch

from nexus_adaptacao.google_operator_runtime import (
    build_operator_runtime,application,OperatorRuntimeRejected)
from nexus_adaptacao.google_operator_login import (
    GoogleLoginIdentityVerifier,SupervisedFirstAdmin,official_google_login_flow)
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_oauth_official_exchange import GoogleWebClientSecret
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher

NOW=datetime(2026,10,23,16,tzinfo=timezone.utc)
ORIGIN='https://runtime-fixture.example.invalid'


class OperatorRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.clock=Mock(return_value=NOW)
        self.connect=Mock(side_effect=AssertionError('SECRET DSN must not be used'))
        self.flow=Mock(side_effect=AssertionError('SECRET Google must not be used'))
        self.keys=Mock()
        self.client=GoogleWebClientSecret('fixture.apps.googleusercontent.com',
            'SECRET-client-fixture',ORIGIN+'/operator/callback')
        self.verifier=GoogleLoginIdentityVerifier(client_id=self.client.client_id,
            certificates={'fixture':'synthetic-not-live-public-certificate'*3},
            certificates_valid_until=NOW+timedelta(minutes=10))
        self.approval=SupervisedFirstAdmin('approval-fixture','verified-sub-fixture',
            'operator-fixture','clinic-fixture','calendar-fixture',NOW+timedelta(minutes=5))
        self.args=dict(origin=ORIGIN,client=self.client,identity_verifier=self.verifier,
            connect=self.connect,cipher=EnvelopeCipher(self.keys),index_key=b'i'*32,
            clock=self.clock,flow_factory=self.flow)

    def build(self,**changes):return build_operator_runtime(**(self.args|changes))
    def no_io(self):
        self.connect.assert_not_called();self.flow.assert_not_called()
        self.assertEqual([],self.keys.mock_calls)

    def request(self,app,path='/operator/login',**changes):
        env={'PATH_INFO':path,'REQUEST_METHOD':'GET','wsgi.url_scheme':'https',
             'HTTP_HOST':ORIGIN[8:],'QUERY_STRING':'','CONTENT_LENGTH':'0'}|changes
        response={}
        def start(status,headers):response.update(status=status,headers=headers)
        response['body']=json.loads(b''.join(app(env,start)))
        return response

    def reject(self,**changes):
        with self.assertRaises(OperatorRuntimeRejected) as got:self.build(**changes)
        self.assertEqual('Operator runtime unavailable',str(got.exception))
        self.assertIsNone(got.exception.__cause__);self.no_io()

    def test_exported_application_default_503(self):
        self.assertTrue(self.request(application)['status'].startswith('503'));self.no_io()

    def test_default_composition_503_and_no_io(self):
        runtime=self.build()
        for path in ('/operator/login','/operator/callback','/oauth/google/start','/healthz'):
            self.assertTrue(self.request(runtime,path)['status'].startswith('503'))
        self.assertFalse(runtime.login_http.core.enabled);self.no_io()

    def test_one_real_store_wired_to_all_boundaries(self):
        runtime=self.build()
        self.assertIs(type(runtime.storage),PostgresOperatorLoginStore)
        self.assertIs(runtime.storage,runtime.login_http.browser_store)
        self.assertIs(runtime.storage,runtime.login_http.core.repository)
        self.assertIs(runtime.storage,runtime.session_resolver._load.__self__)
        self.assertIs(self.clock,runtime.session_resolver._clock)
        self.assertIs(self.clock,runtime.login_http.clock);self.no_io()

    def test_default_flow_is_official_adapter_without_invocation(self):
        args=dict(self.args);args.pop('flow_factory')
        runtime=build_operator_runtime(**args)
        self.assertIs(official_google_login_flow,runtime.login_http.core.flow_factory);self.no_io()

    def test_explicit_enabled_challenge_calls_composed_store_only(self):
        runtime=self.build(enabled=True)
        with patch.object(runtime.storage,'put_start') as put:
            result=self.request(runtime)
        self.assertTrue(result['status'].startswith('200'));put.assert_called_once()
        self.assertFalse(result['body']['google_connected']);self.no_io()

    def test_calendar_remains_blocked_when_login_enabled(self):
        runtime=self.build(enabled=True)
        for path in ('/oauth/google/start','/oauth/google/callback','/calendar','/operator/callback/extra'):
            self.assertTrue(self.request(runtime,path)['status'].startswith('503'))
        self.no_io()

    def test_cross_origin_rejected_before_store(self):
        runtime=self.build(enabled=True)
        with patch.object(runtime.storage,'put_start') as put:
            result=self.request(runtime,HTTP_HOST='foreign.invalid')
        self.assertTrue(result['status'].startswith('400'));put.assert_not_called();self.no_io()

    def test_origin_and_client_must_match_exactly(self):
        for origin in ('http://runtime-fixture.example.invalid',ORIGIN+'/',ORIGIN+':443','https://foreign.invalid'):
            with self.subTest(origin=origin):self.reject(origin=origin)

    def test_login_callback_cannot_use_calendar_or_challenge_route(self):
        for path in ('/oauth/google/callback','/operator/login','/operator/login/start'):
            with self.subTest(path=path):self.reject(client=replace(self.client,redirect_uri=ORIGIN+path))

    def test_wrong_verifier_audience_rejected(self):
        verifier=GoogleLoginIdentityVerifier(client_id='different-client',
            certificates=dict(self.verifier.certificates),certificates_valid_until=self.verifier.certificates_valid_until)
        self.reject(identity_verifier=verifier)

    def test_expired_certificates_rejected_at_construction(self):
        self.clock.return_value=self.verifier.certificates_valid_until
        self.reject()

    def test_expired_bootstrap_or_browser_dict_rejected(self):
        self.reject(bootstrap=replace(self.approval,expires_at=NOW))
        self.reject(bootstrap={'email':'not-identity@example.invalid'})

    def test_supervised_object_is_not_provisioned_or_consumed(self):
        runtime=self.build(bootstrap=self.approval)
        self.assertIs(self.approval,runtime.login_http.bootstrap);self.no_io()

    def test_wrong_types_keys_and_enable_flags_fail_closed(self):
        for changes in ({'enabled':1},{'enabled':'true'},{'index_key':b'short'},
                        {'connect':None},{'flow_factory':None},{'cipher':object()},
                        {'client':object()},{'identity_verifier':object()}):
            with self.subTest(field=list(changes)):self.reject(**changes)

    def test_final_construction_clock_is_fresh(self):
        for after in (NOW-timedelta(seconds=1),self.verifier.certificates_valid_until):
            self.clock.side_effect=[NOW,after]
            self.reject()

    def test_final_construction_checks_bootstrap_expiry(self):
        self.clock.side_effect=[NOW,self.approval.expires_at]
        self.reject(bootstrap=self.approval)

    def test_request_clock_regression_and_expiry_before_store(self):
        runtime=self.build(enabled=True,bootstrap=self.approval)
        for now in (NOW-timedelta(seconds=1),self.approval.expires_at,self.verifier.certificates_valid_until,None):
            self.clock.return_value=now
            with patch.object(runtime.storage,'put_start') as put:
                self.assertTrue(self.request(runtime)['status'].startswith('503'))
            put.assert_not_called()
        self.no_io()

    def test_dependency_errors_redacted(self):
        self.clock.side_effect=RuntimeError('SECRET HOST DSN')
        self.reject()

    def test_status_and_repr_do_not_claim_operational_proof(self):
        runtime=self.build(enabled=True)
        status=runtime.status()
        self.assertTrue(status.pop('login_enabled'))
        self.assertTrue(all(v is False for v in status.values()))
        self.assertNotIn('SECRET',repr(runtime));self.assertNotIn('fixture',repr(runtime))
        self.no_io()


if __name__=='__main__':unittest.main()
