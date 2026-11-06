"""Composed operator enrollment contracts only; no provider/PG/roles/approvals are provisioned."""
import base64
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from nexus_adaptacao import google_integration_runtime as r
from nexus_adaptacao.google_operator_ceremony import PAGE
from nexus_adaptacao.google_operator_login import LoginRejected
import test_google_operator_login as login


class PortTests(unittest.TestCase):
    def env(self):
        return dict(NEXUS_GOOGLE_ENROLLMENT_ENABLED='1',
            NEXUS_GOOGLE_ORIGIN='https://fixture.invalid',
            NEXUS_GOOGLE_ENCRYPTION_KEY_B64=base64.b64encode(b'e'*32).decode(),
            NEXUS_GOOGLE_INDEX_KEY_B64=base64.b64encode(b'i'*32).decode(),
            NEXUS_GOOGLE_CLIENT_ID='fixture-client',NEXUS_GOOGLE_CLIENT_SECRET='fixture-secret',
            NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN='postgresql://nexus_pilot_runtime_v1@fixture.invalid/fixture')
    def request(self, app, path=PAGE, method='GET', **changes):
        env={'PATH_INFO':path,'REQUEST_METHOD':method,'HTTP_HOST':'fixture.invalid',
             'wsgi.url_scheme':'https','QUERY_STRING':'','CONTENT_LENGTH':'0'}
        env.update(changes); result={}
        def output(status,headers):result.update(status=status,headers=headers)
        result['body']=b''.join(app(env,output)); return result

    def test_default_off_before_config_or_dependencies_for_all_new_routes(self):
        certs=Mock(side_effect=AssertionError('No certificate fetch'))
        with patch.object(r,'build_ceremony',side_effect=AssertionError('No construction')):
            for gate in (None, '0', 'true', 'yes'):
                env={'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':'invalid',
                     'NEXUS_GOOGLE_OAUTH_ENABLED':'1', 'NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED':'1'}
                if gate is not None:env['NEXUS_GOOGLE_ENROLLMENT_ENABLED']=gate
                app=r.GoogleIntegrationRuntime(env,cert_fetch=certs)
                for path in r.CEREMONY_ROUTES | r.IDENTIFICATION_ROUTES:
                    self.assertEqual('503 Service Unavailable',self.request(app,path)['status'])
        certs.assert_not_called()

    def test_actual_pairing_page_independent_of_calendar_bindings_without_io(self):
        certs=Mock(side_effect=AssertionError('No certificates on inert pairing page'))
        app=r.GoogleIntegrationRuntime(self.env(),cert_fetch=certs)
        with patch('socket.socket',side_effect=AssertionError('No network')):
            result=self.request(app)
        self.assertEqual('200 OK',result['status']); self.assertIn(b'pareamento',result['body'])
        self.assertNotIn(b'/operator/calendar',result['body'])
        certs.assert_not_called()
        for name in ('NEXUS_GOOGLE_BINDINGS_JSON','NEXUS_GOOGLE_OAUTH_ENABLED'):
            self.assertNotIn(name,app.env)

    def test_local_ceremony_factory_needs_no_binding_and_exposes_no_other_application(self):
        env = dict(self.env(), NEXUS_GOOGLE_ORIGIN='https://localhost')
        with patch.dict(r.os.environ, env, clear=True), patch('socket.socket', side_effect=AssertionError()):
            app = r.local_first_enrollment()
            page = self.request(app, HTTP_HOST='localhost')
            self.assertEqual(page['status'], '200 OK')
            self.assertIn(b'Cadastro supervisionado', page['body'])
            cookie = next(value.split(';')[0] for key,value in page['headers'] if key=='Set-Cookie')
            for path in ('/operator/supervisor', '/operator/calendar/read', '/oauth/google/write/start',
                         '/webhook', '/operator/enroll/approve'):
                with self.subTest(path=path):
                    result = self.request(app, path, HTTP_HOST='localhost', HTTP_COOKIE=cookie)
                    self.assertEqual(result['status'], '404 Not Found')
            self.assertEqual(self.request(app, '/operator/identify', HTTP_HOST='localhost')['status'],
                             '403 Forbidden')
            self.assertEqual(self.request(app, HTTP_HOST='localhost', **{'wsgi.url_scheme':'http'})['status'],
                             '400 Bad Request')

    def test_pairing_rejects_wrong_host_http_and_bad_method(self):
        app=r.GoogleIntegrationRuntime(self.env(),cert_fetch=Mock(side_effect=AssertionError()))
        for changes in ({'HTTP_HOST':'foreign.invalid'},{'wsgi.url_scheme':'http'}):
            self.assertEqual('400 Bad Request',self.request(app,**changes)['status'])
        self.assertEqual('405 Method Not Allowed',self.request(app,method='POST')['status'])

    def test_shared_wsgi_bytes_unchanged_and_registry_reaches_actual_application(self):
        from nexus_adaptacao import meta_webhook_wsgi as host
        raw=Path(host.__file__).read_bytes()
        self.assertEqual('d0057651e2faa3e9144134e878faf00c62172a25',
            hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest())
        app=r.GoogleIntegrationRuntime(self.env(),cert_fetch=Mock(side_effect=AssertionError()))
        with patch.object(r,'application',app):
            self.assertEqual('200 OK',self.request(host.application)['status'])
        self.assertIn(PAGE,r.ROUTES)
        self.assertNotIn('/operator/calendar/write/start',r.ROUTES)
        self.assertNotIn('/operator/calendar/verify',r.ROUTES)

    def test_output_failure_does_not_retry_construct_or_application(self):
        app=r.GoogleIntegrationRuntime(self.env()); builds=[]; calls=[]
        def component(env,start):
            calls.append(1);start('200 OK',[]);return [b'fixture']
        def factory(*args,**kwargs):builds.append(1);return component
        error=BrokenPipeError('fixture-output')
        def output(*args):raise error
        with patch.object(r,'build_ceremony',side_effect=factory):
            with self.assertRaises(BrokenPipeError) as caught:
                app({'PATH_INFO':PAGE},output)
        self.assertIs(error,caught.exception);self.assertEqual([1],calls);self.assertEqual([1],builds)

    def test_malformed_cookie_is_sanitized_before_any_dependencies(self):
        app=r.GoogleIntegrationRuntime(self.env(),cert_fetch=Mock(side_effect=AssertionError()))
        with patch.object(r,'build_ceremony',side_effect=AssertionError('No construction')):
            result=self.request(app,'/operator/login',HTTP_COOKIE='duplicate=one; duplicate=two')
        self.assertEqual('503 Service Unavailable',result['status'])
        self.assertNotIn(b'duplicate',result['body'])
        self.assertEqual('404 Not Found',self.request(app,'/operator/login/unknown',
            HTTP_COOKIE='duplicate=one; duplicate=two')['status'])

    def test_enrollment_does_not_enable_legacy_calendar_or_login_without_pairing(self):
        app=r.GoogleIntegrationRuntime(self.env(),cert_fetch=Mock(side_effect=AssertionError()))
        for path in ('/oauth/google/status','/operator/login'):
            self.assertEqual('503 Service Unavailable',self.request(app,path)['status'])

    def test_only_paired_login_uses_ceremony_and_write_stays_independent(self):
        from nexus_adaptacao.google_operator_identification_http import BROWSER_COOKIE
        app=r.GoogleIntegrationRuntime(self.env())
        def inert(env, start):start('200 OK', []);return [b'fixture']
        ceremony=Mock(return_value=inert)
        with patch.object(r,'build_ceremony',ceremony):
            for path in ('/operator/login','/operator/login/start','/operator/login/callback'):
                self.assertEqual('200 OK', self.request(app,path,
                    HTTP_COOKIE=BROWSER_COOKIE+'='+'b'*43)['status'])
            self.assertEqual(3,ceremony.call_count)
            self.assertEqual('503 Service Unavailable',self.request(app,'/operator/login')['status'])
            write=Mock(side_effect=inert);app._write_runtime=write
            path=next(iter(r.WRITE_ENROLLMENT_ROUTES))
            self.assertEqual('200 OK',self.request(app,path,HTTP_COOKIE=BROWSER_COOKIE+'='+'b'*43)['status'])
            self.assertEqual(3,ceremony.call_count);write.assert_called_once()


class EnrollmentDSNTests(unittest.TestCase):
    def test_missing_or_nonruntime_dsn_rejected_before_any_dependencies(self):
        env=PortTests().env()
        key='NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN'
        env['NEXUS_META_POSTGRES_DSN']='postgresql://owner@fixture.invalid/fixture'
        invalid=(None,'','postgresql://owner@fixture.invalid/fixture',
            'postgresql://fixture.invalid/fixture','not-a-postgres-uri',
            'postgresql://nexus_pilot_runtime_v1@fixture.invalid/fixture?user=owner')
        certs=Mock(side_effect=AssertionError('No certificates'))
        connect=Mock(side_effect=AssertionError('No connection'))
        with patch.object(r,'build_storage_dependencies',side_effect=AssertionError('No storage construction')) as storage:
            for value in invalid:
                settings=dict(env)
                if value is None:settings.pop(key)
                else:settings[key]=value
                with self.subTest(value=value),self.assertRaisesRegex(ValueError,'^Enrollment runtime DSN required$'):
                    r.build_ceremony(settings,cert_fetch=certs,connect=connect)
                result=PortTests().request(r.GoogleIntegrationRuntime(settings,cert_fetch=certs))
                self.assertEqual('503 Service Unavailable',result['status'])
                self.assertNotIn(b'owner',result['body'])
            storage.assert_not_called()
        certs.assert_not_called();connect.assert_not_called()

    def test_explicit_custody_never_reads_legacy_dsn(self):
        class NoLegacyDSN(dict):
            def __getitem__(self,key):
                if key=='NEXUS_META_POSTGRES_DSN':raise AssertionError('Legacy DSN read')
                return super().__getitem__(key)
            def get(self,key,default=None):
                if key=='NEXUS_META_POSTGRES_DSN':raise AssertionError('Legacy DSN read')
                return super().get(key,default)
        env=NoLegacyDSN(PortTests().env());sentinel=object()
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service',return_value=sentinel) as connector:
            # Construction of the real ceremony and explicit storage is lazy.
            r.build_ceremony(env)
            dependencies=r.build_storage_dependencies(env,dsn=env['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN'])
            connector.assert_not_called()
            self.assertIs(sentinel,dependencies.connect())
            connector.assert_called_once_with(env['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN'],
                sslmode='require',connect_timeout=5,
                options='-c statement_timeout=5000 -c lock_timeout=2000',autocommit=False)

    def test_disabled_ceremony_does_not_read_dedicated_dsn(self):
        class GateOnly(dict):
            def get(self,key,default=None):
                if key!='NEXUS_GOOGLE_ENROLLMENT_ENABLED':raise AssertionError('Config read while off')
                return super().get(key,default)
            def __getitem__(self,key):raise AssertionError('Config read while off')
        for gate in (None,'0','true','yes'):
            with self.assertRaisesRegex(ValueError,'^Ceremony disabled$'):
                r.build_ceremony(GateOnly(NEXUS_GOOGLE_ENROLLMENT_ENABLED=gate))

    def test_legacy_default_still_uses_only_original_dsn(self):
        env=PortTests().env();legacy='postgresql://legacy_fixture@fixture.invalid/fixture'
        env['NEXUS_META_POSTGRES_DSN']=legacy
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service',return_value=object()) as connector:
            dependencies=r.build_storage_dependencies(env)
            connector.assert_not_called();dependencies.connect()
            self.assertEqual((legacy,),connector.call_args.args)
        status=r.configuration_status(env)
        self.assertNotIn('NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN',status['missing_settings'])
        self.assertFalse(status['enabled'])


class IssuerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):login.GoogleLoginTests.setUpClass()
    def test_real_ceremony_factory_reuses_scram_and_injects_only_supplied_bootstrap(self):
        from nexus_adaptacao.google_operator_ceremony import pairing_context
        from datetime import timedelta
        f=login.GoogleLoginTests();f.setUp();self.addCleanup(f.doCleanups)
        env=PortTests().env();env['NEXUS_META_POSTGRES_DSN']='postgresql://owner@invalid.example/fixture'
        env['NEXUS_GOOGLE_CLIENT_ID']=login.CLIENT
        certs=Mock(return_value=({'fixture-key':f.public},f.now+timedelta(minutes=5)))
        sentinel=object()
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service',return_value=sentinel) as connect:
            app=r.build_ceremony(env,cert_fetch=certs,clock=lambda:f.now)
            certs.assert_not_called();connect.assert_not_called()
            identify, login_factory, store=app.components(pairing_context(b'i'*32,'b'*64))
            self.assertIs(store,identify.browser_store)
            self.assertIs(store,login_factory(f.approval).browser_store)
            self.assertIs(f.approval,login_factory(f.approval).bootstrap)
            self.assertIsNone(login_factory(None).bootstrap)
            connect.assert_not_called()
            self.assertIs(sentinel,store._connect())
            connect.assert_called_once_with(env['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN'],sslmode='require',
                connect_timeout=5,options='-c statement_timeout=5000 -c lock_timeout=2000',autocommit=False)
    def test_exact_optional_issuer_reuses_real_signed_login(self):
        f=login.GoogleLoginTests();f.setUp();self.addCleanup(f.doCleanups)
        start=f.begin()
        result=f.finish(start,query=urlencode({'state':start[1],'code':'fixture-code-long',
                                              'iss':'https://accounts.google.com'}))
        self.assertEqual(login.SUBJECT,result.session.context.expected_google_account)
        self.assertEqual(1,len(f.exchange_calls))
    def test_login_factory_crosses_deadline_without_exchange(self):
        from datetime import timedelta
        f=login.GoogleLoginTests();f.setUp();self.addCleanup(f.doCleanups)
        started=f.begin();original=f.app.flow_factory
        def late(*args,**kwargs):
            flow=original(*args,**kwargs);f.now+=timedelta(minutes=6);return flow
        f.app.flow_factory=late
        with self.assertRaises(LoginRejected):f.finish(started)
        self.assertEqual([],f.exchange_calls);self.assertTrue(f.repo.claimed)
        self.assertFalse(f.repo.sessions)

    def test_identification_factory_crosses_deadline_without_exchange(self):
        import test_google_operator_identification as identification
        from nexus_adaptacao.google_operator_identification import IdentificationRejected
        f=identification.IdentificationTests();f.setUp();self.addCleanup(f.doCleanups)
        started=f.begin();original=f.app.flow_factory
        def late(*args,**kwargs):
            flow=original(*args,**kwargs)
            f.f.now=f.store.approval.expires_at
            return flow
        f.app.flow_factory=late
        with self.assertRaises(IdentificationRejected):f.finish(started)
        self.assertEqual([],f.f.exchange_calls)
        self.assertTrue(f.store.claimed)  # spent, never automatic retry

    def test_invalid_or_duplicate_issuer_rejected_before_claim_exchange(self):
        for issuer in ('','https://ACCOUNTS.google.com','https://accounts.google.com/',
                       'https://foreign.invalid'):
            f=login.GoogleLoginTests();f.setUp();self.addCleanup(f.doCleanups);start=f.begin()
            query=urlencode({'state':start[1],'code':'fixture-code-long','iss':issuer})
            with self.assertRaises(LoginRejected):f.finish(start,query=query)
            self.assertEqual([],f.exchange_calls);self.assertFalse(f.repo.claimed)
        f=login.GoogleLoginTests();f.setUp();self.addCleanup(f.doCleanups);start=f.begin()
        query=urlencode({'state':start[1],'code':'fixture-code-long','iss':'https://accounts.google.com'})
        with self.assertRaises(LoginRejected):f.finish(start,query=query+'&%69ss=https%3A%2F%2Faccounts.google.com')
        self.assertEqual([],f.exchange_calls);self.assertFalse(f.repo.claimed)


if __name__=='__main__':unittest.main()
