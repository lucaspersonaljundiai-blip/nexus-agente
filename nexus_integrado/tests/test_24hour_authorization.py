"""Explicit TEST authorization lifetime; synthetic OIDC, no provider or live DB."""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys
import unittest

import test_google_operator_login as login_fixture
import test_operator_supervisor_wsgi as wsgi_fixture
from nexus_adaptacao.google_integration_runtime import pilot_session_seconds, PILOT_PROFILE_SETTING
from nexus_adaptacao.google_operator_login import LoginRejected
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver

PROFILE = 'twenty-four-hour-v1'
ORIGIN = 'https://nexus-agenda-login-teste.onrender.com'


class ProfileTests(unittest.TestCase):
    def test_exact_test_origin_and_profile_required(self):
        self.assertIsNone(pilot_session_seconds({}))
        self.assertEqual(8100, pilot_session_seconds({PILOT_PROFILE_SETTING:'two-hour-v1'}))
        self.assertEqual(86400, pilot_session_seconds({PILOT_PROFILE_SETTING:PROFILE,'NEXUS_GOOGLE_ORIGIN':ORIGIN}))
        for origin in ('', 'https://production.invalid', ORIGIN+'/', ORIGIN+'.foreign.invalid', 'http://nexus-agenda-login-teste.onrender.com'):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                pilot_session_seconds({PILOT_PROFILE_SETTING:PROFILE,'NEXUS_GOOGLE_ORIGIN':origin})
        for profile in ('86400',86400,True,'unlimited','twenty-four-hour-v2'):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                pilot_session_seconds({PILOT_PROFILE_SETTING:profile,'NEXUS_GOOGLE_ORIGIN':ORIGIN})

    def test_long_authorization_keeps_five_minute_run_separate(self):
        f=wsgi_fixture.Tests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        f.env.update({PILOT_PROFILE_SETTING:PROFILE,'NEXUS_GOOGLE_ORIGIN':ORIGIN,'NEXUS_OPERATOR_RUN_PROFILE':'five-minute-v1'})
        f.request['HTTP_HOST']=ORIGIN[8:]
        self.assertEqual('404 Not Found',f.call()[0]['status'])
        self.assertEqual(86400,f.app._control._runtime._apps[1].core.app_session_seconds)
        self.assertEqual(300,f.app._control._builder.duration_seconds)
        self.assertIsNone(f.app._control._host)
        f.connect.assert_not_called();f.page.assert_not_called();f.transport.assert_not_called()

    def test_long_authorization_keeps_refresh_fenced_to_explicit_run(self):
        from nexus_adaptacao import operator_supervisor_wsgi as w
        f=wsgi_fixture.Tests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        f.env.update({PILOT_PROFILE_SETTING:PROFILE,'NEXUS_GOOGLE_ORIGIN':ORIGIN,
            'NEXUS_OPERATOR_RUN_PROFILE':'five-minute-v1',w.REFRESH_SETTING:'1',
            w.RUN_SETTING:'authorized-test-run-24h'})
        f.request['HTTP_HOST']=ORIGIN[8:]
        # No private RUNNING fence exists: long login lifetime cannot admit a request.
        self.assertEqual('503 Service Unavailable',f.call()[0]['status'])
        from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
        self.assertIs(type(f.app._control._admission),PostgresPilotRefreshFence)
        self.assertEqual(300,f.app._control._builder.duration_seconds)
        self.assertIsNone(f.app._control._host)
        f.connect.assert_called_once();f.page.assert_not_called();f.transport.assert_not_called()


class SignedLifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):login_fixture.GoogleLoginTests.setUpClass()
    def setUp(self):
        self.f=login_fixture.GoogleLoginTests('runTest');self.f.setUp()
        self.f.app=self.f.build(app_session_seconds=86400)

    def test_signed_login_and_resolver_obey_absolute_24h_expiry(self):
        f=self.f;start=f.now;result=f.finish(f.begin())
        self.assertEqual(start+timedelta(hours=24),result.session.context.expires_at)
        self.assertIn('Max-Age=86400',result.session_cookie)
        resolver=GoogleOAuthOperatorSessionResolver(origin=login_fixture.ORIGIN,
            load_session_by_digest=f.repo.sessions.get,clock=lambda:f.now)
        request={'wsgi.url_scheme':'https','HTTP_HOST':login_fixture.ORIGIN[8:],
            'HTTP_COOKIE':result.session_cookie.split(';')[0]}
        f.now=start+timedelta(hours=23,minutes=59)
        self.assertEqual(result.session.context,resolver(request))
        self.assertEqual(start+timedelta(hours=24),result.session.context.expires_at)
        f.now=start+timedelta(hours=24)
        with self.assertRaises(PermissionError):resolver(request)

    def test_long_session_does_not_extend_login_intent(self):
        f=self.f;started=f.begin()
        self.assertIn('Max-Age=300',started[0].preauth_cookie)
        f.now+=timedelta(seconds=300)
        with self.assertRaises(LoginRejected):f.finish(started)
        self.assertEqual([],f.exchange_calls)
        self.assertEqual({},f.repo.sessions)

    def test_revocation_remains_immediate_with_long_session(self):
        f=self.f;result=f.finish(f.begin())
        key=next(iter(f.repo.sessions));f.repo.sessions[key]=replace(result.session,revoked=True)
        resolver=GoogleOAuthOperatorSessionResolver(origin=login_fixture.ORIGIN,
            load_session_by_digest=f.repo.sessions.get,clock=lambda:f.now)
        with self.assertRaises(PermissionError):resolver({'wsgi.url_scheme':'https',
            'HTTP_HOST':login_fixture.ORIGIN[8:],'HTTP_COOKIE':result.session_cookie.split(';')[0]})

    def test_expired_google_identity_still_refused_before_session_commit(self):
        f=self.f;f.claim_changes={'exp':int(f.now.timestamp())-1}
        with self.assertRaises(LoginRejected):f.finish(f.begin())
        self.assertEqual({},f.repo.sessions)


class RenewalLifetimeTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
        from plan_test_write_scope_renewal import plan_renewal, CurrentWritePolicy, ApprovedServiceConfig
        from nexus_adaptacao.google_approved_service_config_pg import ServiceConfigContent
        from datetime import datetime,timezone
        self.plan=plan_renewal;self.now=datetime(2030,1,1,tzinfo=timezone.utc)
        fields=dict(operator_id='operator-test',clinic_id='clinic-test',calendar_id='calendar-test',
            google_account='123',professional_id='profissional-piloto',unit_id='unidade-piloto')
        policy=CurrentWritePolicy(**fields,policy_ref='policy',consent_ref='consent',credential_ref=(b'c'*32).hex(),
            revision=2,valid_until=self.now-timedelta(seconds=1),write_enrollment_authorized=True,
            clinic_write_consented=True,paused=False,revoked=False)
        content=ServiceConfigContent('consulta-piloto',fields['professional_id'],fields['unit_id'],15,0,0,
            'America/Sao_Paulo',self.now,self.now+timedelta(hours=25))
        approved=ApprovedServiceConfig('source',3,'a'*64,fields['clinic_id'],fields['calendar_id'],content,
            'event','approver','123','grant',1,self.now,None)
        self.args=dict(fields=fields,policy=policy,approved=approved,credential_ref=b'c'*32,now=self.now,
            session_expires_at=self.now+timedelta(hours=25))

    def test_optin_24h_cap_and_legacy_2h_default(self):
        self.assertEqual(self.now+timedelta(hours=2),self.plan(**self.args)['expires_at'])
        result=self.plan(**self.args,authorization_profile=PROFILE)
        self.assertEqual(self.now+timedelta(hours=24),result['expires_at'])
        self.assertEqual('consent',result['preserved_policy_payload']['consent_ref'])
        self.assertEqual(3,result['scope_payload']['config_revision'])

    def test_session_and_configuration_are_independent_hard_limits(self):
        args=self.args|{'session_expires_at':self.now+timedelta(hours=20)}
        self.assertEqual(args['session_expires_at'],self.plan(**args,authorization_profile=PROFILE)['expires_at'])
        config=replace(self.args['approved'],content=replace(self.args['approved'].content,valid_until=self.now+timedelta(hours=18)))
        self.assertEqual(config.content.valid_until,self.plan(**(self.args|{'approved':config}),authorization_profile=PROFILE)['expires_at'])

    def test_unknown_unlimited_or_unconsented_authority_refused(self):
        for profile in ('unlimited',86400,True,None):
            with self.subTest(profile=profile),self.assertRaises(ValueError):self.plan(**self.args,authorization_profile=profile)
        for change in ({'revoked':True},{'clinic_write_consented':False},{'paused':True},{'create_authorized':True}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.plan(**(self.args|{'policy':replace(self.args['policy'],**change)}),authorization_profile=PROFILE)

    def test_atomic_sql_stage_receives_24h_expiry_and_preserves_private_payload(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'tests'))
        from test_test_write_scope_transaction import AtomicStage
        from write_test_scope_transaction import stage_renewal
        from unittest.mock import MagicMock
        f=AtomicStage('runTest');f.setUp()
        now=f.args['now'];approved=f.args['approved']
        f.args['approved']=replace(approved,content=replace(approved.content,valid_until=now+timedelta(hours=25)))
        f.args['session_expires_at']=now+timedelta(hours=25)
        cur=MagicMock();cur.fetchone.side_effect=f.rows
        result=stage_renewal(cur,cipher=f.cipher,index=f.index,authorization_profile=PROFILE,**f.args)
        self.assertEqual(now+timedelta(hours=24),result['expires_at'])
        updates=[c.args for c in cur.execute.call_args_list if c.args[0].startswith('UPDATE ')]
        inserts=[c.args for c in cur.execute.call_args_list if c.args[0].startswith('INSERT ')]
        self.assertEqual(1,len(updates));self.assertEqual(1,len(inserts))
        self.assertEqual(result['expires_at'],updates[0][1][0])
        self.assertEqual(result['expires_at'],inserts[0][1][1])
        self.assertNotIn('ciphertext=',updates[0][0])
        self.assertFalse(any('COMMIT' in c.args[0] for c in cur.execute.call_args_list))


if __name__=='__main__':unittest.main()
