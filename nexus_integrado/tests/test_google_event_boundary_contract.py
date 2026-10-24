"""Offline regression: ambiguous provider dates must never free a slot."""
import unittest
from datetime import datetime, timedelta, timezone

from nexus_adaptacao.google_readonly import (
    CalendarReadOnlyError, fetch_google_busy_snapshot,
)


class GoogleEventBoundaryContractTest(unittest.TestCase):
    def read(self, start, end):
        now = datetime(2026, 10, 24, tzinfo=timezone.utc)
        return fetch_google_busy_snapshot(
            calendar_id='synthetic@group.calendar.google.com',
            professional_id='professional-test', unit_id='unit-test',
            period_start=now, period_end=now + timedelta(days=2),
            bearer_token='SYNTHETIC-NOT-A-CREDENTIAL', fetched_at=now,
            calendar_timezone='America/Sao_Paulo',
            page_loader=lambda *_: {'items': [
                {'id': 'event-test', 'start': start, 'end': end}]})

    def test_ambiguous_boundaries_fail_closed(self):
        start = {'date': '2026-10-24', 'dateTime': '2026-10-24T09:00:00Z'}
        end = {'date': '2026-10-25', 'dateTime': '2026-10-24T10:00:00Z'}
        # Either boundary alone, or both, must not narrow a whole-day blocker
        # into 09:00-10:00 and make a configured afternoon slot appear free.
        for first, last in ((start, end), (start, {'date': end['date']}),
                            ({'date': start['date']}, end)):
            with self.subTest(start=first, end=last):
                with self.assertRaises(CalendarReadOnlyError):
                    self.read(first, last)

    def test_missing_or_mixed_boundary_kind_fails_closed(self):
        for first, last in (({}, {'date': '2026-10-25'}),
                            ({'date': '2026-10-24'}, {}),
                            ({'date': '2026-10-24'},
                             {'dateTime': '2026-10-25T10:00:00Z'})):
            with self.subTest(start=first, end=last):
                with self.assertRaises(CalendarReadOnlyError):
                    self.read(first, last)

    def test_valid_timed_and_all_day_keep_timezone(self):
        timed = self.read({'dateTime': '2026-10-24T09:00:00-03:00'},
                          {'dateTime': '2026-10-24T10:00:00-03:00'})
        self.assertEqual(timed.blockers[0].start.utcoffset(), timedelta(hours=-3))
        self.assertEqual(timed.blockers[0].end - timed.blockers[0].start,
                         timedelta(hours=1))
        whole_day = self.read({'date': '2026-10-24'}, {'date': '2026-10-25'})
        self.assertEqual(whole_day.blockers[0].start.hour, 0)
        self.assertEqual(whole_day.blockers[0].start.utcoffset(), timedelta(hours=-3))
        self.assertEqual(whole_day.blockers[0].end - whole_day.blockers[0].start,
                         timedelta(days=1))
