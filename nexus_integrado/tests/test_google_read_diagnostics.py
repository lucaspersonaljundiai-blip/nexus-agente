"""Offline diagnostic tests; all identities/pages are synthetic fixtures."""
import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import test_google_host_read_reader as fixture
from nexus_adaptacao.google_readonly import CalendarProviderHTTPError, _http_get_json

LOGGER='nexus_adaptacao.google_operator_calendar_reader'
class Tests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.HostReadTests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
    def failure(self, stage, code=0, reason="unknown"):
        with self.assertLogs(LOGGER,level='WARNING') as captured:
            result=self.f.call()
        self.assertEqual(result['status'],503)
        self.assertEqual(captured.output,[f'WARNING:{LOGGER}:calendar_read_failed stage={stage} http_status={code} reason={reason}'])
        self.assertNotIn('SECRET',str(result)+str(captured.output))
    def test_provider_http_code_only(self):
        self.f.page.side_effect=CalendarProviderHTTPError(403)
        self.failure('provider',403)
    def test_provider_arbitrary_exception_never_logged(self):
        self.f.page.side_effect=RuntimeError('SECRET URL bearer event')
        self.failure('provider')
    def test_parser_missing_items_unchanged(self):
        self.f.pages=[{}];self.failure('parser')
    def test_policy_failure_no_provider(self):
        def denied(ctx):raise RuntimeError('SECRET')
        self.f.reader._policy=denied;self.failure('policy');self.f.page.assert_not_called()
    def test_vault_failure_no_provider(self):
        def denied(binding):raise RuntimeError('SECRET')
        self.f.reader._credential=denied;self.failure('vault');self.f.page.assert_not_called()
    def test_session_recheck_failure(self):
        def invalidate(binding):
            self.f.record=None
            return self.f.credential
        self.f.reader._credential=invalidate;self.failure('session_recheck');self.f.page.assert_not_called()
    def test_policy_recheck_failure(self):
        count=0
        def policy(ctx):
            nonlocal count
            count+=1
            if count>1:raise RuntimeError('SECRET')
            return self.f.policy
        self.f.reader._policy=policy;self.failure('policy_recheck');self.f.page.assert_not_called()
    def test_success_no_failure_log(self):
        self.f.pages=[{'items':[]}]
        with self.assertNoLogs(LOGGER):self.assertEqual(self.f.call()['status'],200)
    def test_transport_http_metadata_without_provider_text(self):
        error=HTTPError('https://SECRET.invalid',403,'SECRET',{},None)
        with patch('nexus_adaptacao.google_readonly.build_opener') as opener:
            opener.return_value.open.side_effect=error
            with self.assertRaises(CalendarProviderHTTPError) as found:
                _http_get_json('https://www.googleapis.com/calendar/v3/calendars/fixture/events',{'Authorization':'SECRET'})
        self.assertEqual(found.exception.http_status,403)
        self.assertNotIn('SECRET',str(found.exception))
    def test_hostile_status_is_not_logged(self):
        self.f.page.side_effect=CalendarProviderHTTPError('SECRET')
        self.failure('provider')
    def test_reason_allowlist_and_secret_body_redaction(self):
        for reason,expected in [('accessNotConfigured','accessNotConfigured'),('SECRET','unknown')]:
            raw=('{"error":{"message":"SECRET", "errors":[{"reason":"'+reason+'"}]}}').encode()
            error=HTTPError('https://SECRET.invalid',403,'SECRET',{},io.BytesIO(raw))
            with patch('nexus_adaptacao.google_readonly.build_opener') as opener:
                opener.return_value.open.side_effect=error
                with self.assertRaises(CalendarProviderHTTPError) as found:
                    _http_get_json('https://www.googleapis.com/calendar/v3/calendars/fixture/events',{})
            self.assertEqual(found.exception.reason,expected)
            self.f.page.side_effect=found.exception;self.failure('provider',403,expected)
    def test_error_body_bound(self):
        body=io.BytesIO(b'SECRET'+b'x'*9000)
        error=HTTPError('https://SECRET.invalid',403,'SECRET',{},body)
        with patch('nexus_adaptacao.google_readonly.build_opener') as opener:
            opener.return_value.open.side_effect=error
            with self.assertRaises(CalendarProviderHTTPError) as found:
                _http_get_json('https://www.googleapis.com/calendar/v3/calendars/fixture/events',{})
        self.assertEqual(body.tell(),8193);self.assertEqual(found.exception.reason,'unknown')
    def test_logging_failure_does_not_open_gate(self):
        self.f.pages=[{}]
        with patch(LOGGER+'.logging.getLogger',side_effect=RuntimeError('SECRET')):
            self.assertEqual(self.f.call()['status'],503)

if __name__=='__main__':unittest.main()
