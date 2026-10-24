"""Actual service/policy/vault repositories, synthetic DBAPI and provider pages."""
from datetime import timedelta,datetime
from zoneinfo import ZoneInfo
import unittest
from unittest.mock import Mock
import test_google_service_read_credential as fixtures
from nexus_adaptacao.google_service_calendar_reader import GoogleServiceCalendarReader
from nexus_adaptacao.google_readonly import CalendarReadOnlyError

class ServiceCalendarTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ServiceReadTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.pages=Mock(return_value={'items':[]})
        self.reader=GoogleServiceCalendarReader(credentials=self.f.reader,page_loader=self.pages,
            clock=self.f.clock,enabled=True)
        self.start=self.f.now;self.end=self.start+timedelta(days=1)
    def read(self):return self.reader.read(**self.f.scope,period_start=self.start,period_end=self.end)
    def denied(self):
        with self.assertRaisesRegex(CalendarReadOnlyError,'^Service Calendar read unavailable$') as e:self.read()
        self.assertTrue(e.exception.__suppress_context__)
    def test_default_off_no_authority_clock_or_provider(self):
        self.reader=GoogleServiceCalendarReader(credentials=self.f.reader,page_loader=self.pages,clock=self.f.clock)
        self.denied();self.assertEqual(0,self.f.db.connections)
        self.f.clock.assert_not_called();self.pages.assert_not_called()
    def test_valid_multipage_busy_only_actual_repositories(self):
        self.pages.side_effect=[{'items':[],'nextPageToken':'second'},
            {'items':[{'id':'synthetic-event','summary':'not returned',
                       'start':{'dateTime':'2026-10-24T13:00:00Z'},
                       'end':{'dateTime':'2026-10-24T14:00:00Z'}}]}]
        value=self.read();self.assertEqual(1,len(value.blockers));self.assertEqual(2,self.pages.call_count)
        self.assertEqual(('professional','unit'),(value.professional_id,value.unit_id))
        self.assertFalse(hasattr(value,'slots'));self.assertFalse(hasattr(value,'access_token'))
        self.assertNotIn('not returned',repr(value));self.assertGreaterEqual(self.f.db.role_reads,14*6)
        url,headers=self.pages.call_args.args
        self.assertTrue(url.startswith('https://www.googleapis.com/calendar/v3/calendars/calendar/events?'))
        self.assertEqual('Bearer '+self.f.token['access_token'],headers['Authorization'])
    def test_empty_is_busy_evidence_not_slot_offer(self):
        value=self.read();self.assertEqual((),value.blockers);self.assertFalse(hasattr(value,'slots'))
    def test_untrusted_dependency_and_selector_denied(self):
        with self.assertRaises(ValueError):GoogleServiceCalendarReader(credentials=Mock(),page_loader=self.pages,clock=self.f.clock)
        self.f.scope['service_id']='foreign';self.denied();self.pages.assert_not_called()
    def test_revocation_during_prepage_check_prevents_first_provider_call(self):
        def revoke():
            if self.f.db.grant_reads==9:
                row=list(self.f.db.rows[self.f.grant_loc]);row[4]=True
                self.f.db.rows[self.f.grant_loc]=tuple(row)
        self.f.db.grant_hook=revoke;self.denied();self.pages.assert_not_called()

    def test_revocation_after_first_page_discards_all_and_stops(self):
        def page(*args):
            row=list(self.f.db.policies[self.f.policy_loc]);row[5]=True
            self.f.db.policies[self.f.policy_loc]=tuple(row)
            return {'items':[],'nextPageToken':'second'}
        self.pages.side_effect=page;self.denied();self.assertEqual(1,self.pages.call_count)
    def test_policy_revision_role_or_token_rotation_during_page_denied(self):
        def changed_policy():
            row=self.f.db.policies[self.f.policy_loc];self.f.db.policies[self.f.policy_loc]=(2,*row[1:])
        def changed_role():
            row=list(self.f.db.principal);row[5]=999;self.f.db.principal=tuple(row)
        for change in (changed_policy,changed_role,self.f.seal_token):
            policy=self.f.db.policies[self.f.policy_loc];role=self.f.db.principal;token=self.f.db.tokens[self.f.locator]
            def page(*args):change();return {'items':[]}
            self.pages.side_effect=page;self.denied()
            self.f.db.policies[self.f.policy_loc]=policy;self.f.db.principal=role;self.f.db.tokens[self.f.locator]=token
    def test_second_page_failure_never_returns_partial_or_empty(self):
        self.pages.side_effect=[{'items':[],'nextPageToken':'second'},RuntimeError('synthetic secret')]
        self.denied();self.assertEqual(2,self.pages.call_count)
    def test_aware_utc_elapsed_window_limit_before_io(self):
        self.start=datetime(2026,10,1,12,tzinfo=ZoneInfo('America/New_York'))
        self.end=self.start+timedelta(days=46) # DST fall-back makes physical window 46d+1h.
        self.denied();self.pages.assert_not_called();self.assertEqual(0,self.f.db.connections)
        self.start=self.f.now.replace(tzinfo=None);self.end=self.f.now+timedelta(days=1);self.denied()
    def test_expiry_and_rollback_after_provider_discard_all(self):
        initial=self.f.now
        for delta in (timedelta(minutes=20),timedelta(seconds=-1)):
            self.f.now=initial
            def page(*args):self.f.now+=delta;return {'items':[]}
            self.pages.side_effect=page;self.denied()
    def test_stale_read_completion_over_two_minutes_denied(self):
        def page(*args):self.f.now+=timedelta(minutes=3);return {'items':[]}
        self.pages.side_effect=page;self.denied();self.assertEqual(1,self.pages.call_count)

if __name__=='__main__':unittest.main()
