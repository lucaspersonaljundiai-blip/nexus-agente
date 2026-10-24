"""Factory composition with real adapters and synthetic repository results only."""
import base64
from dataclasses import replace
import json
import unittest
from unittest.mock import Mock, patch

from nexus_adaptacao.google_integration_runtime import build_calendar_reader, ROUTES
from nexus_adaptacao.google_oauth_pg_storage import PostgresOAuthStorage
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_calendar_read_policy_pg import PostgresCalendarReadPolicyRepository
from nexus_adaptacao.google_readonly import CalendarReadOnlyError, _http_get_json
import test_google_operator_calendar_reader as fixtures


class CalendarFactoryTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket', side_effect=AssertionError('Network forbidden')).start()
        self.f=fixtures.OperatorCalendarReaderTests();self.f.setUp()
        self.env={
            'NEXUS_GOOGLE_CALENDAR_READ_ENABLED':'1',
            'NEXUS_GOOGLE_ORIGIN':'https://nexus.example.invalid',
            'NEXUS_GOOGLE_BINDINGS_JSON':json.dumps([['operator','clinic',
                self.f.context.calendar_id,'synthetic-subject']]),
            'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'e'*32).decode(),
            'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'i'*32).decode(),
            'NEXUS_META_POSTGRES_DSN':'postgresql://synthetic.invalid/unreachable'}
        self.connect=Mock(side_effect=AssertionError('No database permitted'))
        self.sessions=patch.object(PostgresOperatorLoginStore,'load_session_by_digest',
            side_effect=self.f.sessions).start()
        self.vault=patch.object(PostgresOAuthStorage,'load_read_credential',
            side_effect=self.f.vault).start()
        self.policies=patch.object(PostgresCalendarReadPolicyRepository,'load_read_policy',
            side_effect=self.f.policies).start()

    def build(self,**changes):
        return build_calendar_reader(self.env,connect=self.connect,
            page_loader=self.f.pages,clock=self.f.clock,**changes)

    def test_two_independent_gates_default_off_without_io(self):
        for enabled,envflag in ((False,'1'),(True,'0'),(1,'1'),(True,None)):
            self.env['NEXUS_GOOGLE_CALENDAR_READ_ENABLED']=envflag
            with self.assertRaisesRegex(ValueError,'Calendar reader configuration unavailable'):
                self.build(enabled=enabled)
        self.connect.assert_not_called();self.f.clock.assert_not_called()
        self.sessions.assert_not_called();self.policies.assert_not_called()
        self.vault.assert_not_called();self.f.pages.assert_not_called()

    def test_authorized_synthetic_composition_and_no_constructor_io(self):
        reader=self.build(enabled=True)
        self.connect.assert_not_called();self.f.clock.assert_not_called()
        self.sessions.assert_not_called();self.policies.assert_not_called()
        self.vault.assert_not_called();self.f.pages.assert_not_called()
        result=self.f.read(reader)
        self.assertEqual((),result.blockers)
        self.assertEqual('pro',result.professional_id)
        self.assertEqual(1,self.f.pages.call_count)
        self.assertGreaterEqual(self.policies.call_count,4)

    def test_link_or_env_gate_never_substitutes_current_read_consent(self):
        self.f.policy=replace(self.f.policy,clinic_consented=False)
        with self.assertRaises(CalendarReadOnlyError):self.f.read(self.build(enabled=True))
        self.vault.assert_not_called();self.f.pages.assert_not_called()

    def test_configured_binding_limits_repository_even_valid_session(self):
        self.env['NEXUS_GOOGLE_BINDINGS_JSON']=json.dumps([['operator','clinic',
            self.f.context.calendar_id,'different-subject']])
        with self.assertRaises(CalendarReadOnlyError):self.f.read(self.build(enabled=True))
        self.policies.assert_not_called();self.vault.assert_not_called()
        self.f.pages.assert_not_called()

    def test_missing_invalid_config_fails_without_io_or_leaks(self):
        original=dict(self.env)
        bad=[(key,None) for key in original if key!='NEXUS_GOOGLE_CALENDAR_READ_ENABLED']
        bad += [('NEXUS_GOOGLE_BINDINGS_JSON','[]'),
                ('NEXUS_GOOGLE_BINDINGS_JSON','synthetic-sensitive-bad-json'),
                ('NEXUS_GOOGLE_ORIGIN','http://invalid.example'),
                ('NEXUS_META_POSTGRES_DSN','sqlite:///not-allowed'),
                ('NEXUS_GOOGLE_INDEX_KEY_B64',original['NEXUS_GOOGLE_ENCRYPTION_KEY_B64'])]
        for key,value in bad:
            with self.subTest(key=key):
                self.env=original|{key:value}
                with self.assertRaisesRegex(ValueError,'^Calendar reader configuration unavailable$'):
                    self.build(enabled=True)
        self.connect.assert_not_called();self.f.pages.assert_not_called()

    def test_default_transport_is_reviewed_get_only_not_called_or_routed(self):
        reader=build_calendar_reader(self.env,enabled=True,connect=self.connect,clock=self.f.clock)
        self.assertIs(_http_get_json,reader._page)
        self.assertFalse(any('calendar/read' in route for route in ROUTES))
        self.connect.assert_not_called();self.f.clock.assert_not_called()


if __name__=='__main__':unittest.main()
