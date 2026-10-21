"""OFFLINE regression: Google pages cannot mix occupied and free states.

No OAuth, network, patient content or external calendar modifications.
"""
import unittest
from datetime import datetime, timedelta, timezone

from nexus_adaptacao.google_readonly import (
    CalendarReadOnlyError, fetch_google_busy_snapshot,
)

START = datetime(2026, 10, 21, 8, tzinfo=timezone.utc)
END = START + timedelta(days=3)


def event(event_id="a", *, status="confirmed", transparency="opaque", hour=9):
    first = START + timedelta(days=1, hours=hour)
    return {
        "id": event_id, "status": status, "transparency": transparency,
        "start": {"dateTime": first.isoformat()},
        "end": {"dateTime": (first + timedelta(hours=1)).isoformat()},
    }


class Loader:
    def __init__(self, *pages):
        self.pages = list(pages)
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append((url, headers))
        if not self.pages:
            raise RuntimeError("No next page")
        return self.pages.pop(0)


def read(*pages, **kwargs):
    loader = Loader(*pages)
    result = fetch_google_busy_snapshot(
        calendar_id="offline-test-calendar",
        professional_id="professional-1", unit_id="unit-1",
        bearer_token="FAKE_TOKEN_DO_NOT_DEPLOY", period_start=START,
        period_end=END, fetched_at=START, page_loader=loader, **kwargs)
    return result, loader


class GoogleBusyFreePaginationLimits(unittest.TestCase):
    def test_01_busy_to_transparent_on_another_page_fails(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": [event()], "nextPageToken": "p2"},
                 {"items": [event(transparency="transparent")]})

    def test_02_transparent_to_busy_on_another_page_fails(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": [event(transparency="transparent")],
                  "nextPageToken": "p2"},
                 {"items": [event()]})

    def test_03_busy_to_cancelled_on_same_page_fails(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": [event(), event(status="cancelled")]})

    def test_04_cancelled_to_busy_on_another_page_fails(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": [event(status="cancelled")], "nextPageToken": "p2"},
                 {"items": [event()]})

    def test_05_cancelled_with_changed_hour_fails(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": [event(status="cancelled")], "nextPageToken": "p2"},
                 {"items": [event(status="cancelled", hour=11)]})

    def test_06_same_transparent_event_is_idempotent(self):
        snapshot, loader = read(
            {"items": [event(transparency="transparent")], "nextPageToken": "p2"},
            {"items": [event(transparency="transparent")]})
        self.assertEqual(snapshot.blockers, ())
        self.assertEqual(len(loader.calls), 2)

    def test_07_identical_cancelled_events_are_idempotent(self):
        snapshot, _ = read({"items": [event(status="cancelled"),
                                      event(status="cancelled")]})
        self.assertEqual(snapshot.blockers, ())

    def test_08_missing_id_for_free_event_fails_closed(self):
        malformed = event(transparency="transparent")
        del malformed["id"]
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": [malformed]})

    def test_09_oversized_id_for_cancelled_event_fails_closed(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": [event("X" * 2049, status="cancelled")]})

    def test_10_exact_event_budget_is_accepted(self):
        snapshot, _ = read({"items": [event("a"), event("b")]},
                           max_events=2)
        self.assertEqual(len(snapshot.blockers), 2)

    def test_11_more_than_event_budget_fails_even_with_duplicates(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": [event(), event(), event()]},
                 max_events=2)

    def test_12_event_budget_enforced_across_pages(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": [event()], "nextPageToken": "p2"},
                 {"items": [event("b")]},
                 max_events=1)

    def test_13_one_page_over_google_result_limit_is_rejected(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": [event()] * 2501}, max_events=10_000)

    def test_14_oversized_next_page_token_is_rejected(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": [], "nextPageToken": "q" * 2049})

    def test_15_invalid_boolean_event_budget_is_rejected(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": []}, max_events=True)

    def test_16_invalid_boolean_page_limit_is_rejected(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": []}, max_pages=True)

    def test_17_event_budget_excessive_configuration_denied(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": []}, max_events=100_001)

    def test_18_json_key_reordering_does_not_create_false_conflict(self):
        original = event()
        duplicate = {key: original[key] for key in reversed(tuple(original))}
        snapshot, _ = read({"items": [original, duplicate]})
        self.assertEqual(len(snapshot.blockers), 1)

    def test_19_private_title_not_exposed_in_conflicting_event_error(self):
        private = {**event(status="cancelled"),
                   "summary": "FAKE_CONFIDENTIAL_PATIENT_LABEL"}
        with self.assertRaises(CalendarReadOnlyError) as err:
            read({"items": [event()], "nextPageToken": "p2"},
                 {"items": [private]})
        self.assertNotIn("FAKE_CONFIDENTIAL_PATIENT_LABEL", str(err.exception))

    def test_20_separate_busy_and_transparent_ids_keep_correct_blockers(self):
        snap, _ = read({"items": [event("busy"), event("free", transparency="transparent")]})
        self.assertEqual(len(snap.blockers), 1)

    def test_21_busy_status_change_is_conservatively_rejected(self):
        with self.assertRaises(CalendarReadOnlyError):
            read({"items": [event(status="tentative")], "nextPageToken": "p2"},
                 {"items": [event(status="confirmed")]})


if __name__ == "__main__":
    unittest.main()
