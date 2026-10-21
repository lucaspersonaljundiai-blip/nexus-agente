"""Prevent offline Google OAuth fixture tokens ever invoking a real transport.

All tests deliberately run with NO provider credentials, calendar data or
network. Monkeypatching verifies even low-level callers deny the fake token.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import unittest

from nexus_adaptacao.google_clinic_reader import (
    ClinicGoogleReadGrant, read_scoped_google_busy,
)
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_readonly import (
    CalendarReadOnlyError, _http_get_json, fetch_google_busy_snapshot,
)

NOW=datetime(2026,10,21,19,tzinfo=timezone.utc)
CAL="mock-only-calendar@group.calendar.google.com"
SCOPE=CalendarScope(CAL,"prof-a","unit-a")
TOKEN="mock.google.access."+"a"*32
URI="https://www.googleapis.com/calendar/v3/calendars/mock-only-calendar%40group.calendar.google.com/events"
READ="https://www.googleapis.com/auth/calendar.events.readonly"
START=NOW+timedelta(days=1)
END=START+timedelta(hours=1)


class GoogleFixtureCannotReachNetworkTests(unittest.TestCase):
    def setUp(self):
        self.grant=ClinicGoogleReadGrant(
            clinic_id="clinic-a",calendar_ids=(CAL,),
            calendar_scopes=(SCOPE,),
            granted_scopes=(READ,),expires_at=NOW+timedelta(hours=1),
            bearer_token=TOKEN,clinic_consented_upstream=True,
            operator_authorized_upstream=True,integration_paused=False,
            fixture_only=True,
        )
        self.fake_calls=[]

    def fake_page(self,url,headers):
        self.fake_calls.append((url,headers))
        return {"items":[]}

    def scoped(self,**changes):
        kwargs=dict(grant=self.grant,clinic_id="clinic-a",scope=SCOPE,
                    period_start=START,period_end=END,now=NOW,
                    page_loader=None)
        kwargs.update(changes)
        return read_scoped_google_busy(**kwargs)

    def low_level(self,**changes):
        kwargs=dict(calendar_id=CAL,professional_id="prof-a",unit_id="unit-a",
                    period_start=START,period_end=END,bearer_token=TOKEN,
                    fetched_at=NOW,page_loader=None)
        kwargs.update(changes)
        return fetch_google_busy_snapshot(**kwargs)

    def test_marked_fixture_requires_explicit_mock_loader(self):
        with patch("nexus_adaptacao.google_readonly.build_opener",
                   side_effect=AssertionError("network would have been invoked")) as network:
            with self.assertRaises(PermissionError):
                self.scoped()
            network.assert_not_called()

    def test_mock_loader_still_allows_safe_fixture_busy_read(self):
        snapshot=self.scoped(page_loader=self.fake_page)
        self.assertEqual(snapshot.blockers,())
        self.assertEqual(len(self.fake_calls),1)
        self.assertEqual(self.fake_calls[0][1]["Authorization"],"Bearer "+TOKEN)

    def test_low_level_reader_rejects_mock_token_without_transport(self):
        with patch("nexus_adaptacao.google_readonly.build_opener",
                   side_effect=AssertionError("network would have been invoked")) as network:
            with self.assertRaises(CalendarReadOnlyError):
                self.low_level()
            network.assert_not_called()

    def test_direct_http_transport_refuses_mock_token_before_opening(self):
        with patch("nexus_adaptacao.google_readonly.build_opener",
                   side_effect=AssertionError("network would have been invoked")) as network:
            with self.assertRaises(CalendarReadOnlyError):
                _http_get_json(URI, {"Authorization":"Bearer "+TOKEN,
                                    "Accept":"application/json"})
            network.assert_not_called()

    def test_flag_removed_by_caller_does_not_bypass_low_level_guard(self):
        altered=replace(self.grant,fixture_only=False)
        with patch("nexus_adaptacao.google_readonly.build_opener",
                   side_effect=AssertionError("network would have been invoked")) as network:
            with self.assertRaises(CalendarReadOnlyError):
                self.scoped(grant=altered)
            network.assert_not_called()

    def test_fixture_flag_requires_actual_boolean(self):
        for flag in (None,1,"true",False if False else []):
            with self.subTest(flag=repr(flag)),self.assertRaises(ValueError):
                replace(self.grant,fixture_only=flag)

    def test_low_level_with_injected_page_remains_offline(self):
        result=self.low_level(page_loader=self.fake_page)
        self.assertEqual(result.blockers,())
        self.assertEqual(len(self.fake_calls),1)

    def test_unrelated_fake_bearer_still_requires_normal_scope_controls(self):
        with self.assertRaises(PermissionError):
            self.scoped(grant=replace(self.grant,clinic_id="clinic-b"),
                        page_loader=self.fake_page)
        self.assertFalse(self.fake_calls)

    def test_scope_escalation_is_still_rejected_on_fixture(self):
        with self.assertRaises(PermissionError):
            replace(self.grant,granted_scopes=(
                "https://www.googleapis.com/auth/calendar.events",))

    def test_disabled_or_expired_fixture_cannot_invoke_page_loader(self):
        with self.assertRaises(PermissionError):
            self.scoped(grant=replace(self.grant,integration_paused=True),
                        page_loader=self.fake_page)
        with self.assertRaises(PermissionError):
            self.scoped(grant=replace(self.grant,expires_at=NOW+timedelta(minutes=1)),
                        page_loader=self.fake_page)
        self.assertFalse(self.fake_calls)


if __name__=="__main__":
    unittest.main()
