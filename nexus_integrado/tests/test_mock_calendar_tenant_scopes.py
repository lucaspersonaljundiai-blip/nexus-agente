"""Strict tenant isolation for the OFFLINE SQLite calendar provider.

Professional IDs are tenant-local, not globally unique identities. An event
cannot be moved to a different clinic by reusing the same calendar ID.
"""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nexus_adaptacao.calendar_saga import CalendarSaga, SagaCommand
from nexus_adaptacao.mock_calendar_writer import (
    SQLiteMockCalendar, CalendarWriteConflict, CalendarWriteRejected,
)


START = datetime(2026, 11, 2, 9, tzinfo=timezone.utc)
END = START + timedelta(hours=1)


class MockCalendarTenantScopes(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.file = Path(t.name) / "calendar.sqlite"
        self.saga_file = Path(t.name) / "saga.sqlite"
        self.provider = SQLiteMockCalendar(self.file)

    def change(self, clinic, calendar, request, *, event=None, expected_revision=0,
               start=START, end=END, professional="professional-1",
               operation="create", expected_event_version=None,
               fail_before_commit=False):
        return self.provider.change(
            operation=operation,
            clinic_id=clinic,
            calendar_id=calendar,
            event_id=event or ("event-" + request),
            professional_id=professional,
            unit_id="unit-1",
            start=start, end=end,
            idempotency_key=request,
            expected_revision=expected_revision,
            expected_event_version=expected_event_version,
            fail_before_commit=fail_before_commit,
        )

    def test_identical_professional_ids_in_two_clinics_do_not_collide(self):
        a = self.change("clinic-A", "calendar-A", "req-A")
        b = self.change("clinic-B", "calendar-B", "req-B")
        self.assertEqual((a.revision, b.revision), (1, 1))
        self.assertEqual(len(self.provider.events("calendar-A")), 1)
        self.assertEqual(len(self.provider.events("calendar-B")), 1)

    def test_same_clinic_same_professional_different_calendars_cannot_overlap(self):
        self.change("clinic-A", "calendar-A", "req-A")
        with self.assertRaises(CalendarWriteConflict):
            self.change("clinic-A", "calendar-A-second", "req-B")
        self.assertEqual(self.provider.revision("calendar-A-second"), 0)
        self.assertEqual(self.provider.events("calendar-A-second"), ())

    def test_calendar_cannot_be_rebound_to_another_clinic(self):
        self.change("clinic-A", "calendar-A", "req-A")
        with self.assertRaises(CalendarWriteRejected):
            self.change("clinic-B", "calendar-A", "req-B",
                        expected_revision=1, start=END, end=END + timedelta(hours=1))
        self.assertEqual(self.provider.revision("calendar-A"), 1)

    def test_failed_write_does_not_establish_calendar_ownership(self):
        with self.assertRaises(OSError):
            self.change("clinic-A", "calendar-Z", "failed", fail_before_commit=True)
        self.assertEqual(self.provider.revision("calendar-Z"), 0)
        self.assertEqual(self.change("clinic-B", "calendar-Z", "retry").revision, 1)
        with self.assertRaises(CalendarWriteRejected):
            self.change("clinic-A", "calendar-Z", "other",
                        expected_revision=1, start=END, end=END + timedelta(hours=1))

    def test_scopes_survive_provider_restart(self):
        self.change("clinic-A", "calendar-A", "req-A")
        self.provider = SQLiteMockCalendar(self.file)
        self.assertEqual(self.change("clinic-A", "calendar-A", "req-A").revision, 1)
        with self.assertRaises(CalendarWriteRejected):
            self.change("clinic-B", "calendar-A", "req-A")
        self.assertEqual(self.change("clinic-B", "calendar-B", "req-B").revision, 1)

    def test_legacy_unscoped_calendar_is_conservatively_conflicting(self):
        self.provider.change(
            operation="create", calendar_id="legacy-calendar", event_id="old",
            professional_id="professional-1", unit_id="unit-1",
            start=START, end=END, idempotency_key="legacy", expected_revision=0)
        with self.assertRaises(CalendarWriteConflict):
            self.change("clinic-B", "calendar-B", "req-B")
        self.assertEqual(self.provider.revision("calendar-B"), 0)
        with self.assertRaises(CalendarWriteRejected):
            self.change("clinic-B", "legacy-calendar", "try-to-claim",
                        expected_revision=1, start=END, end=END + timedelta(hours=1))

    def test_scoped_replay_is_idempotent_but_wrong_clinic_is_refused(self):
        first = self.change("clinic-A", "calendar-A", "req-A")
        self.assertEqual(first, self.change("clinic-A", "calendar-A", "req-A"))
        with self.assertRaises(CalendarWriteRejected):
            self.change("clinic-B", "calendar-A", "req-A")
        self.assertEqual(self.provider.revision("calendar-A"), 1)

    def test_two_sagas_separate_clinics_same_request_and_professional(self):
        saga = CalendarSaga(self.saga_file, self.provider)
        def cmd(clinic, calendar, event):
            return SagaCommand(
                clinic_id=clinic, request_id="shared-request",
                operation="create", calendar_id=calendar, event_id=event,
                professional_id="professional-1", unit_id="unit-1",
                start=START, end=END, expected_revision=0,
            )
        a = saga.submit(cmd("clinic-A", "calendar-A", "event-A"))
        b = saga.submit(cmd("clinic-B", "calendar-B", "event-B"))
        self.assertEqual((a.status, b.status), ("committed", "committed"))
        self.assertEqual(saga.summary("clinic-A"), {"committed": 1})
        self.assertEqual(saga.summary("clinic-B"), {"committed": 1})
        self.assertEqual(saga.recover("clinic-A"), ())
        self.assertEqual(saga.recover("clinic-B"), ())
        self.assertEqual(self.provider.revision("calendar-A"), 1)
        self.assertEqual(self.provider.revision("calendar-B"), 1)


if __name__ == "__main__":
    unittest.main()
