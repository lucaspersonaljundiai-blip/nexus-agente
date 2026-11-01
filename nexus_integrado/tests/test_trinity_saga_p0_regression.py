"""Regression tests for the existing offline saga. No Google/Meta/network access."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nexus_adaptacao.calendar_saga import (
    CalendarSaga, SagaCommand, SagaRejected, SimulatedInterruption,
)
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar


class SagaRecoveryP0Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.provider = SQLiteMockCalendar(root / "provider.sqlite3")
        self.saga = CalendarSaga(root / "journal.sqlite3", self.provider)
        start = datetime(2027, 1, 4, 13, 0, tzinfo=timezone.utc)
        self.command = SagaCommand(
            clinic_id="clinic-demo", request_id="request-001",
            operation="create", calendar_id="calendar-demo",
            event_id="event-001", professional_id="doctor-demo",
            unit_id="unit-demo", start=start,
            end=start + timedelta(minutes=30),
            expected_revision=0,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_replay_after_external_commit_is_idempotent(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.command, interrupt_at="after_external")
        self.assertEqual(len(self.provider.events("calendar-demo")), 1)
        progress = self.saga.process("clinic-demo", "request-001")
        self.assertEqual(progress.status, "committed")
        self.assertTrue(progress.simulated)
        self.assertFalse(progress.google_written)
        self.assertEqual(progress.messages_sent, 0)
        self.assertEqual(len(self.provider.events("calendar-demo")), 1)
        self.assertEqual(
            self.saga.process("clinic-demo", "request-001").status, "committed"
        )
        self.assertEqual(len(self.provider.events("calendar-demo")), 1)

    def test_same_request_cannot_change_immutable_intent(self):
        self.saga.prepare(self.command)
        altered = SagaCommand(**{
            **vars(self.command), "end": self.command.end + timedelta(minutes=15)
        })
        with self.assertRaises(SagaRejected):
            self.saga.prepare(altered)
        self.assertEqual(self.saga.status("clinic-demo", "request-001").status, "pending")

    def test_invalid_revision_rejected_before_write(self):
        invalid = SagaCommand(**{**vars(self.command), "expected_revision": True})
        with self.assertRaises(SagaRejected):
            self.saga.prepare(invalid)
        self.assertEqual(self.provider.events("calendar-demo"), ())


    def test_external_drift_requires_review_not_false_confirmation(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.command, interrupt_at="after_external")
        shifted = self.command.start + timedelta(hours=1)
        self.provider.change(
            operation="move", calendar_id="calendar-demo",
            event_id="event-001", professional_id="doctor-demo",
            unit_id="unit-demo", start=shifted,
            end=shifted + timedelta(minutes=30),
            idempotency_key="independent-external-edit",
            expected_revision=1, expected_event_version=1,
        )
        result = self.saga.process("clinic-demo", "request-001")
        self.assertEqual(result.status, "review_required")
        self.assertEqual(result.review_reason, "EXTERNAL_DRIFT_AFTER_COMMIT")
        self.assertFalse(result.local_mirror_updated)
        self.assertFalse(result.google_written)
        self.assertEqual(result.messages_sent, 0)

if __name__ == "__main__":
    unittest.main()
