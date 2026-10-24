"""Offline regression for Google's compatibility end on unspecified-end events.

Provider contract: https://developers.google.com/workspace/calendar/api/v3/reference/events
No real provider, credentials or network are used.
"""
from copy import deepcopy
import unittest
from urllib.parse import parse_qs, urlsplit

from tests.test_google_readonly import FakeTransport, NORMAL, make
from nexus_adaptacao.google_readonly import CalendarReadOnlyError


class UnspecifiedEventEndTests(unittest.TestCase):
    def test_potentially_busy_unspecified_or_malformed_end_never_returns_snapshot(self):
        for value in (True, 1, 0, None, 'false', [], {}):
            with self.subTest(value=value):
                event = dict(NORMAL, endTimeUnspecified=value)
                with self.assertRaises(CalendarReadOnlyError):
                    make(FakeTransport({'items': [event]}))

    def test_projection_requests_flag_and_absent_or_false_preserve_valid_interval(self):
        for event in (deepcopy(NORMAL), dict(NORMAL, endTimeUnspecified=False)):
            transport = FakeTransport({'items': [event]})
            snapshot = make(transport)
            self.assertEqual(len(snapshot.blockers), 1)
            self.assertEqual(snapshot.blockers[0].end.hour, 10)
            fields = parse_qs(urlsplit(transport.calls[0][0]).query)['fields'][0]
            self.assertIn('endTimeUnspecified', fields)
            self.assertNotIn('summary', fields)

    def test_explicitly_free_or_cancelled_remain_nonblocking_but_changes_are_detected(self):
        for label in ({'status': 'cancelled'}, {'transparency': 'transparent'}):
            event = {'id': 'free-event', 'endTimeUnspecified': True, **label}
            self.assertEqual(make(FakeTransport({'items': [event]})).blockers, ())
            changed = dict(event, endTimeUnspecified=False)
            with self.assertRaises(CalendarReadOnlyError):
                make(FakeTransport({'items': [event], 'nextPageToken': 'second'},
                                   {'items': [changed]}))
