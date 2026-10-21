"""Offline pagination regression: a Google event may not move mid-snapshot."""
import unittest
from datetime import datetime, timedelta, timezone

from nexus_adaptacao.google_readonly import (
    CalendarReadOnlyError, fetch_google_busy_snapshot,
)


START = datetime(2026, 10, 21, 8, tzinfo=timezone.utc)
END = START + timedelta(days=3)


def event(event_id="event-a", *, hour=10, duration=1):
    a = START + timedelta(days=1, hours=hour - 8)
    b = a + timedelta(hours=duration)
    return {
        "id": event_id,
        "status": "confirmed",
        "start": {"dateTime": a.isoformat()},
        "end": {"dateTime": b.isoformat()},
    }


class MockPages:
    def __init__(self, *pages):
        self.pages = list(pages)
        self.calls = 0

    def __call__(self, url, headers):
        self.calls += 1
        if not self.pages:
            raise RuntimeError("missing page")
        return self.pages.pop(0)


def fetch(*pages):
    loader = MockPages(*pages)
    result = fetch_google_busy_snapshot(
        calendar_id="offline-calendar@example.com",
        professional_id="professional-1",
        unit_id="unit-1",
        period_start=START, period_end=END,
        bearer_token="FICTIONAL_DO_NOT_DEPLOY",
        fetched_at=START,
        page_loader=loader,
    )
    return result, loader.calls


class GooglePaginationIdentityTests(unittest.TestCase):
    def test_identical_event_on_two_pages_is_idempotent(self):
        result, calls = fetch(
            {"items": [event()], "nextPageToken": "next"},
            {"items": [event()]},
        )
        self.assertEqual(len(result.blockers), 1)
        self.assertEqual(calls, 2)

    def test_same_event_id_moved_to_different_start_is_rejected(self):
        with self.assertRaises(CalendarReadOnlyError):
            fetch({"items": [event()], "nextPageToken": "next"},
                  {"items": [event(hour=11)]})

    def test_same_event_id_moved_within_a_single_page_is_rejected(self):
        with self.assertRaises(CalendarReadOnlyError):
            fetch({"items": [event(), event(hour=12)]})

    def test_same_event_id_end_changed_is_rejected(self):
        with self.assertRaises(CalendarReadOnlyError):
            fetch({"items": [event()], "nextPageToken": "next"},
                  {"items": [event(duration=2)]})

    def test_different_event_ids_on_different_pages_are_accepted(self):
        result, calls = fetch(
            {"items": [event("event-a")], "nextPageToken": "next"},
            {"items": [event("event-b", hour=11)]},
        )
        self.assertEqual(len(result.blockers), 2)
        self.assertEqual(calls, 2)

    def test_same_time_different_event_ids_are_not_merged(self):
        result, _ = fetch({"items": [event("event-a"), event("event-b")]})
        self.assertEqual(len(result.blockers), 2)

    def test_corruption_error_does_not_expose_event_title(self):
        private = {**event(hour=11), "summary": "fixture-private-patient-title"}
        with self.assertRaises(CalendarReadOnlyError) as err:
            fetch({"items": [event()], "nextPageToken": "next"},
                  {"items": [private]})
        self.assertNotIn("fixture-private-patient-title", str(err.exception))


if __name__ == "__main__":
    unittest.main()
