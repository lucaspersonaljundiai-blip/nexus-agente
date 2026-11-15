"""Focused offline composition and bounded-duration preflight; no real DB/provider."""
from datetime import datetime,timedelta,timezone
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock,patch
import unittest
import test_google_operator_login as login_fixture
import test_operator_supervisor_wsgi as wsgi_fixture
from nexus_adaptacao.google_integration_runtime import GoogleIntegrationRuntime,pilot_session_seconds,PILOT_PROFILE_SETTING
from nexus_adaptacao.google_oauth_operator_session import AuthenticatedOperatorSession
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_operator_calendar_reader import CurrentCalendarReadPolicy
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_oauth_pg_storage import StoredGoogleReadCredential
from nexus_adaptacao.operator_pilot_scope_pg import ScopedOperatorHostBuilder

class ProfileTests(unittest.TestCase):
    def test_default_and_strict_optin(self):
        self.assertIsNone(pilot_session_seconds({}))
        self.assertEqual(8100,pilot_session_seconds({PILOT_PROFILE_SETTING:'two-hour-v1'}))
        for v in ('7200','8100','1',True,8100,'unlimited'):
            with self.subTest(v=v),self.assertRaises(ValueError):pilot_session_seconds({PILOT_PROFILE_SETTING:v})
    def test_profile_is_part_of_runtime_cache_key(self):
        f=wsgi_fixture.Tests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        builder=Mock(return_value=('oauth','login'))
        runtime=GoogleIntegrationRuntime(f.env,builder=builder,cert_fetch=f.certs,dsn_setting='NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN')
        runtime._backend_apps(f.request);self.assertEqual(1,builder.call_count)
        f.env[PILOT_PROFILE_SETTING]='two-hour-v1'
        runtime._backend_apps(f.request);self.assertEqual(2,builder.call_count)
        runtime._backend_apps(f.request);self.assertEqual(2,builder.call_count)
    def test_wsgi_wires_both_session_and_control_optin(self):
        f=wsgi_fixture.Tests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        f.env[PILOT_PROFILE_SETTING]='two-hour-v1'
        self.assertEqual('404 Not Found',f.call()[0]['status'])
        c=f.app._control
        self.assertTrue(c._two_hour_profile)
        self.assertEqual(8100,c._runtime._apps[1].core.app_session_seconds)
        f.connect.assert_not_called();f.page.assert_not_called();f.transport.assert_not_called()
    def test_wsgi_legacy_remains_default(self):
        f=wsgi_fixture.Tests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        self.assertEqual('404 Not Found',f.call()[0]['status'])
        self.assertFalse(f.app._control._two_hour_profile)
        self.assertIsNone(f.app._control._runtime._apps[1].core.app_session_seconds)

class SignedSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):login_fixture.GoogleLoginTests.setUpClass()
    def setUp(self):
        self.f=login_fixture.GoogleLoginTests('runTest');self.f.setUp()
        self.f.app=self.f.build(app_session_seconds=8100)
    def test_real_signature_two_hour_plus_preparation_without_extending_id_token(self):
        f=self.f;start=f.now;result=f.finish(f.begin())
        self.assertEqual(start+timedelta(seconds=8100),result.session.context.expires_at)
        self.assertIn('Max-Age=8100',result.session_cookie)
    def test_real_signature_expired_identity_rejected(self):
        f=self.f;f.claim_changes={'exp':int(f.now.timestamp())-1}
        with self.assertRaises(login_fixture.LoginRejected):f.finish(f.begin())
        self.assertEqual({},f.repo.sessions)

class DummyCursor:
    def close(self):pass
class DummyConnection:
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def cursor(self):return DummyCursor()

class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime.now(timezone.utc);self.opens=self.now+timedelta(minutes=1);self.end=self.opens+timedelta(hours=2)
        self.context=OperatorContext('s'*43,'operator','clinic','calendar','subject','c'*43,self.now+timedelta(seconds=8100))
        self.record=AuthenticatedOperatorSession(self.context,self.now,False,True)
        self.read=CurrentCalendarReadPolicy('operator','clinic','subject',CalendarScope('calendar','professional','unit'),'UTC','v1',self.end,True,True,False,False)
        self.credential=StoredGoogleReadCredential('clinic','calendar','subject','synthetic',self.end+timedelta(seconds=121),('https://www.googleapis.com/auth/calendar.events.readonly','openid'))
        self.write_policy=SimpleNamespace(valid_until=self.end+timedelta(seconds=31))
        self.write_token=SimpleNamespace(expires_at=self.end+timedelta(seconds=121))
        self.resolve=Mock(return_value=self.context);self.resolve._load=Mock(side_effect=lambda digest:self.record)
        self.reader=SimpleNamespace(_resolve=self.resolve,check_read_authorization=Mock(side_effect=lambda e:self.read),_credential=Mock(side_effect=lambda b:self.credential))
        self.configs=SimpleNamespace(load_configuration=Mock())
        # Production provider supplies bound load_configuration; this fixture keeps that interface.
        self.provider=SimpleNamespace(load_configuration=SimpleNamespace(__self__=self.configs))
        self.candidate=SimpleNamespace(_provider=self.provider,_authority=SimpleNamespace(_binding=('operator','clinic','calendar','subject','professional','unit')),check_ready=Mock(side_effect=lambda **kwargs:(self.write_policy,self.write_token)))
        self.host=SimpleNamespace(_worker=SimpleNamespace(_composition=SimpleNamespace(_adapter=SimpleNamespace(_candidate=self.candidate))))
        self.builder=object.__new__(ScopedOperatorHostBuilder);self.builder._reader=self.reader
        # Bypassing __init__ still requires its explicit finite-profile state.
        self.builder.duration_seconds=7200
        self.builder._connect=lambda:DummyConnection();self.builder._clock=lambda:self.now
        self.window=dict(database_now=self.now,opens_at=self.opens,closes_at=self.end,duration_seconds=7200,run_id='approved-run-fixture')
        self.env={'HTTP_COOKIE':'__Host-nexus_operator_session='+'a'*43}
        self.guard=patch('nexus_adaptacao.family_pilot_window.locked_current_window',side_effect=lambda c,k:self.window)
        self.guard.start();self.addCleanup(self.guard.stop)
    def check(self):return self.builder.two_hour_deadline(self.env,self.context,self.host)
    def test_full_window_not_time_since_login(self):
        self.assertEqual(self.end,self.check())
        self.configs.load_configuration.assert_called_once()
        self.assertEqual(self.end,self.configs.load_configuration.call_args.kwargs['required_until'])

    def test_unpublished_host_coverage_needs_no_patient_execution_handoff(self):
        # Real factory entry guard: no patient handoff exists during START.
        from nexus_adaptacao.family_operator_write_factory import OperatorWriteCandidateFactory
        candidate=object.__new__(OperatorWriteCandidateFactory)
        candidate._cancel_enabled=candidate._reschedule_enabled=True
        candidate._can_execute=lambda:False
        with self.assertRaises(PermissionError):
            candidate.check_ready()
        # A cold supervisor must still validate coverage without executing writes.
        def readiness(*,require_execution=True,**kwargs):
            if require_execution and candidate._can_execute() is not True:
                raise PermissionError('No patient execution handoff')
            return self.write_policy,self.write_token
        self.candidate.check_ready.side_effect=readiness
        self.assertEqual(self.end,self.check())
        self.candidate.check_ready.assert_called_once_with(require_execution=False)


    def test_change_coverage_checks_still_validate_both_policies_without_execution(self):
        from dataclasses import make_dataclass
        Policy=make_dataclass('Policy',[('valid_until',datetime),('cancel_authorized',bool),('reschedule_authorized',bool)])
        self.write_policy=Policy(self.end+timedelta(seconds=31),False,False)
        self.builder._changes={'cancel_enabled':True,'reschedule_enabled':True}
        def readiness(*,operation='create',require_execution=True):
            if require_execution:
                raise PermissionError('No patient execution handoff')
            return replace(self.write_policy,cancel_authorized=operation=='cancel',reschedule_authorized=operation=='reschedule'),self.write_token
        self.candidate.check_ready.side_effect=readiness
        self.assertEqual(self.end,self.check())
        self.assertEqual([{'require_execution':False},
            {'operation':'cancel','require_execution':False},
            {'operation':'reschedule','require_execution':False}],
            [call.kwargs for call in self.candidate.check_ready.call_args_list])

    def test_short_read_token_does_not_claim_two_hours(self):
        self.credential=replace(self.credential,expires_at=self.now+timedelta(hours=1))
        with self.assertRaises(PermissionError):self.check()
    def test_short_write_token_does_not_claim_two_hours(self):
        self.write_token.expires_at=self.now+timedelta(hours=1)
        with self.assertRaises(PermissionError):self.check()
    def test_existing_operation_margins_preserved(self):
        self.credential=replace(self.credential,expires_at=self.end+timedelta(seconds=120))
        with self.assertRaises(PermissionError):self.check()
        self.credential=replace(self.credential,expires_at=self.end+timedelta(seconds=121))
        for seconds in (30,31,119,120):
            self.write_token.expires_at=self.end+timedelta(seconds=seconds)
            with self.subTest(seconds=seconds),self.assertRaises(PermissionError):self.check()
        self.write_token.expires_at=self.end+timedelta(seconds=121)
        self.assertEqual(self.end,self.check())
    def test_short_read_or_write_policy_rejected(self):
        self.read=replace(self.read,valid_until=self.end-timedelta(seconds=1))
        with self.assertRaises(PermissionError):self.check()
        self.read=replace(self.read,valid_until=self.end);self.write_policy.valid_until=self.end-timedelta(seconds=1)
        with self.assertRaises(PermissionError):self.check()
    def test_old_authentication_rejected(self):
        self.record=replace(self.record,authenticated_at=self.now-timedelta(minutes=15,seconds=1))
        with self.assertRaises(PermissionError):self.check()
    def test_revoked_session_rejected(self):
        self.record=replace(self.record,revoked=True)
        with self.assertRaises(PermissionError):self.check()
    def test_short_session_rejected(self):
        self.context=replace(self.context,expires_at=self.end-timedelta(seconds=1));self.record=replace(self.record,context=self.context);self.resolve.return_value=self.context
        with self.assertRaises(PermissionError):self.check()
    def test_already_open_or_unversioned_window_rejected(self):
        self.window['database_now']=self.opens
        with self.assertRaises(PermissionError):self.check()
        self.window['database_now']=self.now;self.window['run_id']=None
        with self.assertRaises(PermissionError):self.check()
    def test_late_preflight_never_mounts_shortened_window(self):
        self.builder._clock=lambda:self.opens
        with self.assertRaises(PermissionError):self.check()
    def test_configuration_or_scope_coverage_failure_propagates(self):
        self.configs.load_configuration.side_effect=PermissionError('insufficient approved duration')
        with self.assertRaises(PermissionError):self.check()
    def test_current_revocation_checks_still_run_after_credential_io(self):
        self.resolve.side_effect=[self.context,replace(self.context,operator_id='foreign')]
        with self.assertRaises(PermissionError):self.check()


class ControlCoverageTests(unittest.TestCase):
    def setUp(self):
        import test_operator_supervisor_control as fixture
        self.f=fixture.Tests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.f.control._two_hour_profile=True
        self.f.control._builder.duration_seconds=7200
    def test_coverage_failure_stops_unpublished_host(self):
        self.f.control._builder.two_hour_deadline=Mock(side_effect=PermissionError('short credential'))
        self.assertEqual('503 Service Unavailable',self.f.call()['status'])
        self.assertIsNone(self.f.control._host)
        self.assertFalse(self.f.host._active.is_set())
    def test_timer_uses_window_end_not_longer_session_end(self):
        f=self.f;deadline=f.context.expires_at-timedelta(seconds=1)
        f.control._builder.two_hour_deadline=Mock(return_value=deadline)
        # Synthetic control clock before approved future opening; resolver retains
        # independently checked fixture time. This tests timer wiring only.
        f.control._clock=lambda:deadline-timedelta(seconds=7201)
        self.assertEqual('200 OK',f.call()['status'])
        self.assertEqual(7201,f.control._expiry.interval)
    def test_publication_crossing_start_rejected(self):
        f=self.f;deadline=f.context.expires_at
        f.control._builder.two_hour_deadline=Mock(return_value=deadline)
        f.control._clock=lambda:deadline-timedelta(seconds=7200)
        self.assertEqual('503 Service Unavailable',f.call()['status'])
        self.assertIsNone(f.control._host)


class CoverageMarginTests(unittest.TestCase):
    setUp=CoverageTests.setUp
    check=CoverageTests.check
    def test_session_margin_strictly_exceeds_thirty_seconds(self):
        for seconds in (0,30):
            self.context=replace(self.context,expires_at=self.end+timedelta(seconds=seconds))
            self.record=replace(self.record,context=self.context);self.resolve.return_value=self.context
            with self.subTest(seconds=seconds),self.assertRaises(PermissionError):self.check()
        self.context=replace(self.context,expires_at=self.end+timedelta(seconds=31))
        self.record=replace(self.record,context=self.context);self.resolve.return_value=self.context
        self.assertEqual(self.end,self.check())
    def test_write_policy_margin_strictly_exceeds_thirty_seconds(self):
        for seconds in (0,30):
            self.write_policy.valid_until=self.end+timedelta(seconds=seconds)
            with self.subTest(seconds=seconds),self.assertRaises(PermissionError):self.check()
        self.write_policy.valid_until=self.end+timedelta(seconds=31)
        self.assertEqual(self.end,self.check())
