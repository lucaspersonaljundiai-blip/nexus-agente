"""Runtime composition: signed Google fixtures + explicit DBAPI/browser fakes.

No PostgreSQL, sockets or provider calls. Existing real-PG evidence is separate.
"""
from datetime import datetime,timedelta,timezone
from unittest.mock import Mock
import unittest
import test_google_operator_identification_http as http_fixtures
import test_google_operator_identification_pg as pg_fixtures
from nexus_adaptacao.google_integration_runtime import (
    GoogleIntegrationRuntime,build_identification_application,ROUTES,IDENTIFICATION_ROUTES,application)
from nexus_adaptacao.google_operator_identification_http import BASE

class IdentificationRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):http_fixtures.IdentificationHTTPTests.setUpClass()
    def setUp(self):
        self.h=http_fixtures.IdentificationHTTPTests();self.h.setUp();self.addCleanup(self.h.doCleanups)
        self.pg=pg_fixtures.IdentificationPGTests();self.pg.setUp()
        self.pg.a=self.h.f.store.approval
        # Core state methods use existing locked fixture; private sink uses actual
        # PG adapter with scripted DBAPI. This does NOT prove real SQL/atomicity.
        for name in ('claim_supervisor','put_identification','take_identification'):
            setattr(self.pg.store,name,getattr(self.h.f.store,name))
        self.cert_fetch=Mock(side_effect=AssertionError('No certificate fetch'))
        self.legacy_builder=Mock(side_effect=AssertionError('No legacy composition'))
    def build(self,**changes):
        args=dict(client=self.h.f.client,verifier=self.h.f.f.verifier,
            identification_store=self.pg.store,browser_store=self.h.store,
            supervisor_challenge=self.h.f.challenge,browser_digest=self.pg.a.browser_digest,
            clock=lambda:self.h.f.f.now,flow_factory=self.h.f.f.factory)
        args.update(changes);return build_identification_application(**args)
    def mount(self,app):
        runtime=GoogleIntegrationRuntime({},identification=app,
            cert_fetch=self.cert_fetch,builder=self.legacy_builder)
        self.h.app=runtime;return runtime
    def sink_steps(self):
        now=self.h.f.f.now
        return [self.pg.select(),('FROM nexus_identification_v1.intents',(self.pg.a.expires_at,now)),
            self.pg.clock(now),('INSERT INTO nexus_identification_v1.candidates',None),self.pg.clock(now)]
    def test_default_factory_and_runtime_do_no_io(self):
        self.mount(self.build())
        for path in IDENTIFICATION_ROUTES:self.assertEqual(503,self.h.request(path)['status'])
        self.assertEqual(0,self.pg.calls);self.assertFalse(self.h.f.store.used)
        self.cert_fetch.assert_not_called();self.legacy_builder.assert_not_called()
        self.assertIsNone(application.identification)
    def test_absent_injection_closed_even_with_oauth_enabled(self):
        self.h.app=GoogleIntegrationRuntime({'NEXUS_GOOGLE_OAUTH_ENABLED':'1'},cert_fetch=self.cert_fetch)
        for path in IDENTIFICATION_ROUTES:self.assertEqual(503,self.h.request(path)['status'])
        self.cert_fetch.assert_not_called();self.assertEqual(0,self.pg.calls)
    def test_signed_http_to_encrypted_private_intake_without_calendar_bindings(self):
        app=self.build(enabled=True);self.mount(app)
        started=self.h.start();db=self.pg.use(self.sink_steps())
        result=self.h.finish(started)
        self.assertEqual(200,result['status']);self.assertEqual(1,db.commits)
        self.assertEqual('awaiting_private_supervisor_review',result['body']['state'])
        self.assertFalse(result['body']['operator_authenticated']);self.assertFalse(result['body']['administrator_authorized'])
        envelope=db.queries[3][1][4:]
        data=self.pg.crypto._open('identification-candidate',self.pg.a.challenge_digest,envelope)
        self.assertEqual(self.pg.a.challenge_digest.hex(),data['challenge_digest'])
        self.assertEqual(1,len(self.h.f.f.exchange_calls));self.cert_fetch.assert_not_called();self.legacy_builder.assert_not_called()
        self.assertEqual(403,self.h.finish(started)['status']);self.assertEqual(1,self.pg.calls)
    def test_shared_store_clock_and_digest_are_exact(self):
        app=self.build(enabled=True)
        self.assertIs(app.core.store,self.pg.store);self.assertIs(app._sink._store,self.pg.store)
        self.assertIs(app.clock,app.core.clock);self.assertIs(app.clock,app._sink._clock)
        self.assertEqual(self.pg.a.challenge_digest,app._sink._challenge)
        self.assertEqual(self.pg.a.browser_digest,app._sink._browser)
        self.assertEqual(0,self.pg.calls)
    def test_missing_or_invalid_dependencies_deny_before_connection(self):
        for changes in ({'identification_store':None},{'browser_digest':b'bad'},
                        {'supervisor_challenge':'email@example.invalid'},{'enabled':'1'}):
            with self.assertRaises(ValueError):self.build(**changes)
        self.assertEqual(0,self.pg.calls)
    def test_mismatched_runtime_origin_is_not_accepted(self):
        with self.assertRaises(ValueError):GoogleIntegrationRuntime(
            {'NEXUS_GOOGLE_ORIGIN':'https://foreign.invalid'},identification=self.build(enabled=True))
        self.assertEqual(0,self.pg.calls)
    def test_context_browser_mismatch_denies_intake(self):
        self.mount(self.build(enabled=True,browser_digest=b'z'*32));started=self.h.start()
        db=self.pg.use([self.pg.select()]);self.assertEqual(403,self.h.finish(started)['status'])
        self.assertEqual(0,db.commits);self.assertEqual(1,len(self.h.f.f.exchange_calls))
    def test_supervisor_revoked_at_intake_never_reports_success(self):
        self.mount(self.build(enabled=True));started=self.h.start();steps=self.sink_steps()[:3]
        steps[0]=self.pg.select(self.pg.challenge_row(revoked=True));db=self.pg.use(steps)
        self.assertEqual(403,self.h.finish(started)['status']);self.assertEqual(0,db.commits)
    def test_six_existing_routes_keep_original_builder_and_routing(self):
        calls=[]
        def marker(name):
            def app(env,start):calls.append((name,env['PATH_INFO']));start('204 No Content',[]);return []
            return app
        env={'NEXUS_GOOGLE_OAUTH_ENABLED':'1','NEXUS_GOOGLE_ORIGIN':self.h.origin}
        from nexus_adaptacao.google_integration_runtime import _REQUIRED
        env.update({name:'synthetic' for name in _REQUIRED if name not in env})
        cert=Mock(return_value=({},datetime.now(timezone.utc)+timedelta(minutes=3)))
        builder=Mock(return_value=(marker('oauth'),marker('login')))
        runtime=GoogleIntegrationRuntime(env,cert_fetch=cert,builder=builder,identification=self.build())
        expected={'/oauth/google/status':'GET','/oauth/google/start':'POST','/oauth/google/callback':'GET',
            '/operator/login':'GET','/operator/login/start':'POST','/operator/login/callback':'GET'}
        self.assertEqual(expected,ROUTES)
        for path,method in expected.items():
            responses=[];runtime(self.h.environ(path,method),lambda status,headers:responses.append(status))
            self.assertEqual(['204 No Content'],responses)
        self.assertEqual([('login' if p.startswith('/operator/') else 'oauth',p) for p in expected],calls)
        self.assertEqual(1,cert.call_count);self.assertEqual(1,builder.call_count)
    def test_wsgi_failure_is_not_recaught_or_retried(self):
        runtime=self.mount(self.build(enabled=True));started=self.h.start();db=self.pg.use(self.sink_steps())
        calls=[];error=BrokenPipeError('fixture')
        def broken(status,headers):calls.append(status);raise error
        with self.assertRaises(BrokenPipeError) as caught:runtime(self.h.environ(**self.h.callback_args(started)),broken)
        self.assertIs(error,caught.exception);self.assertEqual(['200 OK'],calls);self.assertEqual(1,db.commits)
        self.assertEqual(1,len(self.h.f.f.exchange_calls))

if __name__=='__main__':unittest.main()
