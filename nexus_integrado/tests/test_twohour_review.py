"""Offline lifecycle tests. Mock verifier is NOT real OIDC verification evidence."""
from datetime import timedelta
from dataclasses import replace
import unittest
import test_google_operator_login as login_fixture
SUBJECT, ORIGIN = login_fixture.SUBJECT, login_fixture.ORIGIN
from nexus_adaptacao.google_operator_login import LoginRejected, session_digest
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver, OperatorSessionRejected
from nexus_adaptacao import family_pilot_window as window

class AppSessionTests(unittest.TestCase):
    public='synthetic-certificate-placeholder-not-for-OIDC-verification'
    build=login_fixture.GoogleLoginTests.build
    factory=login_fixture.GoogleLoginTests.factory
    begin=login_fixture.GoogleLoginTests.begin
    finish=login_fixture.GoogleLoginTests.finish
    _finish_under_network_guard=login_fixture.GoogleLoginTests._finish_under_network_guard
    def signed(self,nonce): return 'synthetic-id-token'
    def setUp(self):
        login_fixture.GoogleLoginTests.setUp(self)
        self.token_expiry=self.now+timedelta(seconds=60)
        def verify(**kwargs):
            if kwargs['now']>=self.token_expiry: raise LoginRejected('expired')
            return 'https://accounts.google.com', SUBJECT, self.token_expiry
        self.verifier.verify=verify
    def resolver(self,result):
        resolve=GoogleOAuthOperatorSessionResolver(origin=ORIGIN,load_session_by_digest=self.repo.sessions.get,clock=lambda:self.now)
        env={'wsgi.url_scheme':'https','HTTP_HOST':ORIGIN[8:],'HTTP_COOKIE':result.session_cookie.split(';')[0]}
        return lambda:resolve(env)
    def test_legacy_default_still_caps_to_id_token(self):
        result=self.finish(self.begin())
        self.assertEqual(self.token_expiry,result.session.context.expires_at)
    def test_legacy_default_still_caps_to_fifteen_minutes(self):
        self.token_expiry=self.now+timedelta(hours=1)
        result=self.finish(self.begin())
        self.assertEqual(self.now+timedelta(minutes=15),result.session.context.expires_at)
    def test_optin_two_hours_and_no_sliding_renewal(self):
        self.app=self.build(app_session_seconds=7200)
        start=self.now; result=self.finish(self.begin()); resolve=self.resolver(result)
        self.assertEqual(start+timedelta(hours=2),result.session.context.expires_at)
        self.assertIn('Max-Age=7200',result.session_cookie)
        self.now=start+timedelta(seconds=7199);self.assertEqual(result.session.context,resolve())
        self.now=start+timedelta(seconds=7200)
        with self.assertRaises(OperatorSessionRejected):resolve()
    def test_optin_rejects_invalid_types_and_unbounded_duration(self):
        for value in (True,False,0,900,7199,7201,'7200',7200.0):
            with self.subTest(value=value),self.assertRaises(ValueError):self.build(app_session_seconds=value)
    def test_optin_does_not_accept_expired_identity(self):
        self.app=self.build(app_session_seconds=7200);self.token_expiry=self.now
        with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.assertEqual({},self.repo.sessions)
    def test_optin_commit_delayed_past_identity_expiry_fails(self):
        self.app=self.build(app_session_seconds=7200);original=self.repo.commit_login
        def delayed(**kwargs):
            self.assertEqual(self.token_expiry,kwargs['deadline'])
            self.now=self.token_expiry
            return original(**kwargs)
        self.repo.commit_login=delayed
        with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.assertEqual({},self.repo.sessions)
    def test_optin_late_commit_ack_withholds_cookie(self):
        self.app=self.build(app_session_seconds=7200);original=self.repo.commit_login
        def delayed(**kwargs):
            result=original(**kwargs);self.now=self.token_expiry;return result
        self.repo.commit_login=delayed
        with self.assertRaises(LoginRejected):self.finish(self.begin())
        self.assertEqual(1,self.repo.commit_count) # uncertain delivery requires reconciliation
    def test_optin_revocation_remains_effective(self):
        self.app=self.build(app_session_seconds=7200);result=self.finish(self.begin());resolve=self.resolver(result)
        self.now+=timedelta(minutes=30)
        key=session_digest(result.session_cookie.split(';')[0].split('=',1)[1])
        self.repo.sessions[key]=replace(result.session,revoked=True)
        with self.assertRaises(OperatorSessionRejected):resolve()
    test_foreign_csrf=login_fixture.GoogleLoginTests.test_foreign_preauth_or_csrf_does_not_burn_rightful_state
    test_replay=login_fixture.GoogleLoginTests.test_replay_callback_does_not_exchange_twice
    test_disabled=login_fixture.GoogleLoginTests.test_disabled_default_never_creates_intent_or_calls_provider

class WindowCursor:
    def __init__(self,now):self.now=now;self.row=None;self.result=None
    def execute(self,sql,params=None):
        if 'CLOCK_TIMESTAMP()' in sql:self.result=(self.now,)
        elif 'INSERT INTO' in sql:
            self.result=None if self.row else params[1:3]
            if self.row is None:self.row=params[1:3]
        elif 'SELECT opens_at' in sql:self.result=self.row
        else:raise AssertionError(sql)
    def fetchone(self):return self.result

class WindowTests(unittest.TestCase):
    def setUp(self):
        self.now=window.parse_local_start('2026-10-31','17:00');self.cur=WindowCursor(self.now)
        self.start=self.now+timedelta(minutes=1)
    def test_legacy_default_unchanged(self):
        result=window.configure(self.cur,'fixture-clinic',starts_at=self.start)
        self.assertEqual(300,result['duration_seconds']);self.assertEqual(timedelta(minutes=5),self.cur.row[1]-self.cur.row[0])
    def test_two_hour_boundaries_and_no_reopen(self):
        result=window.configure(self.cur,'fixture-clinic',starts_at=self.start,duration_seconds=7200)
        self.assertEqual(7200,result['duration_seconds'])
        self.assertEqual('waiting',window.phase(self.cur,'fixture-clinic'))
        self.cur.now=self.start;self.assertEqual('open',window.phase(self.cur,'fixture-clinic',lock=True))
        self.cur.now=self.start+timedelta(seconds=7199);self.assertEqual('open',window.phase(self.cur,'fixture-clinic'))
        self.cur.now=self.start+timedelta(hours=2);self.assertEqual('closed',window.phase(self.cur,'fixture-clinic'))
        old=self.cur.row
        with self.assertRaises(PermissionError):window.configure(self.cur,'fixture-clinic',starts_at=self.cur.now+timedelta(minutes=1),duration_seconds=7200)
        self.assertEqual(old,self.cur.row)
    def test_invalid_profiles_rejected_before_database(self):
        for value in (True,False,0,900,7201,7200.0,'7200'):
            with self.subTest(value=value),self.assertRaises(ValueError):window.configure(self.cur,'fixture-clinic',starts_at=self.start,duration_seconds=value)
        self.assertIsNone(self.cur.row)
    def test_past_start_rejected(self):
        with self.assertRaises(ValueError):window.configure(self.cur,'fixture-clinic',starts_at=self.now,duration_seconds=7200)
    def test_copy_no_longer_claims_five_minutes(self):
        self.assertNotIn('cinco',window.phase_reply('open'));self.assertNotIn('cinco',window.phase_reply('closed'))
