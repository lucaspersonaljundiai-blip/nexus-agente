"""Scenarios B/C/D: real SQLite files, mock provider, no external services.

Separate Python processes reopen the same files. This exercises local disk
durability, NOT PostgreSQL, Google API idempotency or distributed guarantees.
"""
import json
import socket
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from nexus_adaptacao.advance_bridge import AdvanceBridge, AdvanceRejected
from nexus_adaptacao.booking_bridge import BookingBridge
from nexus_adaptacao.calendar_saga import CalendarSaga, SimulatedInterruption
from nexus_adaptacao.cancel_bridge import CancelBridge, CancelRejected
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.integrity import inspect_agenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from test_advance_bridge import fixture, NOW


WORKER = '''
import json, socket, sys
from pathlib import Path
from unittest.mock import patch
from nexus_adaptacao.advance_bridge import AdvanceBridge
from nexus_adaptacao.cancel_bridge import CancelBridge
from nexus_adaptacao.calendar_saga import CalendarSaga
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
root = Path(sys.argv[1])
with patch.object(socket.socket, "connect", side_effect=AssertionError("Network forbidden")):
    provider = SQLiteMockCalendar(root / "provider.sqlite")
    saga = CalendarSaga(root / "saga.sqlite", provider)
    cls = AdvanceBridge if sys.argv[2] == "move" else CancelBridge
    bridge = cls(root / "agenda.sqlite", "a", saga)
    result = bridge.process(sys.argv[3])
    print(json.dumps({"status": result.status, "google_written": result.google_written}))
'''


class MorpheusDurableScenarios(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "agenda.sqlite"
        self.provider = SQLiteMockCalendar(self.root / "provider.sqlite")
        self.saga = CalendarSaga(self.root / "saga.sqlite", self.provider)
        self.agenda = DurableAgenda.create(self.path, "a", fixture())
        self.booking = BookingBridge(self.path, "a", self.saga)
        self.move = AdvanceBridge(self.path, "a", self.saga)
        self.cancel = CancelBridge(self.path, "a", self.saga)
        offer = self.agenda.create_offer("p0", now=NOW)
        created = self.booking.submit(offer.offer_id, "s3", "create", now=NOW)
        self.assertEqual(created.status, "confirmed")
        self.booking_id = created.booking_id
        with self.agenda.lock:
            raw = self.agenda.lock.db.execute(
                "SELECT command_json FROM booking_bridge WHERE clinic_id=? AND request_id=?",
                ("a", "create")).fetchone()[0]
        command = json.loads(raw)
        self.calendar_id = command["calendar_id"]
        self.event_id = command["event_id"]
        self.offer = self.agenda.create_offer("p0", now=NOW)
        network = patch.object(socket.socket, "connect", side_effect=AssertionError("Network forbidden"))
        network.start()
        self.addCleanup(network.stop)

    def local(self):
        return DurableAgenda.open(self.path, "a")

    def child(self, operation, request):
        result = subprocess.run([sys.executable, "-c", WORKER, str(self.root), operation, request],
                                capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"status": "confirmed", "google_written": False})

    def test_b_c_move_then_cancel_across_processes_and_replays(self):
        self.assertEqual(self.move.stage(self.offer.offer_id, "s0", "move", now=NOW).status,
                         "pending_external")
        self.assertEqual(self.local().bookings[self.booking_id].slot_id, "s3")
        self.child("move", "move")
        self.child("move", "move")
        self.assertEqual(self.local().bookings[self.booking_id].slot_id, "s0")
        self.assertEqual(len(self.provider.events(self.calendar_id)), 1)
        self.assertEqual(self.provider.revision(self.calendar_id), 2)
        self.cancel.stage(self.booking_id, "cancel", now=NOW)
        self.assertEqual(len(self.provider.events(self.calendar_id)), 1)
        self.child("cancel", "cancel")
        self.child("cancel", "cancel")
        self.assertEqual(self.provider.events(self.calendar_id), ())
        self.assertEqual(self.provider.revision(self.calendar_id), 3)
        self.assertEqual(self.local().active_count(), 0)
        self.assertEqual(inspect_agenda(self.local())["issues"], {})
        with self.agenda.lock:
            released = self.agenda.lock.db.execute(
                "SELECT slot_id, COUNT(*) FROM cascade_events WHERE clinic_id=? GROUP BY slot_id",
                ("a",)).fetchall()
        self.assertCountEqual(released, [("s3", 1), ("s0", 1)])

    def test_b_move_reconciles_after_external_commit_without_second_write(self):
        self.move.stage(self.offer.offer_id, "s0", "move", now=NOW)
        with self.assertRaises(SimulatedInterruption):
            self.move.process("move", interrupt_at="after_external")
        self.assertEqual(self.move.status("move").status, "pending_external")
        self.assertEqual(self.local().bookings[self.booking_id].slot_id, "s3")
        self.assertEqual(self.provider.revision(self.calendar_id), 2)
        self.child("move", "move")
        self.assertEqual(self.local().bookings[self.booking_id].slot_id, "s0")
        self.assertEqual(self.provider.revision(self.calendar_id), 2)

    def test_c_cancel_reconciles_after_external_commit_before_freeing_slot(self):
        self.cancel.stage(self.booking_id, "cancel", now=NOW)
        with self.assertRaises(SimulatedInterruption):
            self.cancel.process("cancel", interrupt_at="after_external")
        self.assertEqual(self.cancel.status("cancel").status, "pending_external")
        self.assertEqual(self.provider.events(self.calendar_id), ())
        self.assertNotIn("s3", [s.slot_id for s in self.local().available_for("p1", now=NOW)])
        self.child("cancel", "cancel")
        self.assertIn("s3", [s.slot_id for s in self.local().available_for("p1", now=NOW)])
        self.assertEqual(self.provider.revision(self.calendar_id), 2)

    def test_d_timeout_after_provider_applied_move_is_not_false_confirmation(self):
        self.move.stage(self.offer.offer_id, "s0", "move", now=NOW)
        original = self.provider.change
        def applied_but_reply_lost(**kwargs):
            original(**kwargs)
            raise TimeoutError("Synthetic lost reply after commit")
        with patch.object(self.provider, "change", side_effect=applied_but_reply_lost):
            with self.assertRaises(TimeoutError):
                self.move.process("move")
        self.assertEqual(self.move.status("move").status, "pending_external")
        self.assertEqual(self.local().bookings[self.booking_id].slot_id, "s3")
        self.assertEqual(self.provider.revision(self.calendar_id), 2)
        self.child("move", "move")
        self.assertEqual(self.provider.revision(self.calendar_id), 2)
        self.assertEqual(len(self.provider.events(self.calendar_id)), 1)

    def test_d_other_clinic_cannot_cancel_or_recover_request(self):
        DurableAgenda.create(self.path, "b", fixture())
        foreign = CancelBridge(self.path, "b", self.saga)
        with self.assertRaises(CancelRejected):
            foreign.stage(self.booking_id, "cross-clinic", now=NOW)
        self.cancel.stage(self.booking_id, "cancel", now=NOW)
        with self.assertRaises(LookupError):
            foreign.process("cancel")
        self.assertEqual(foreign.recover(), ())
        self.assertEqual(self.provider.revision(self.calendar_id), 1)
        self.assertEqual(len(self.provider.events(self.calendar_id)), 1)

    def test_d_move_and_cancel_compete_for_same_booking(self):
        barrier = Barrier(2)
        def attempt(operation):
            barrier.wait(timeout=5)
            try:
                if operation == "move":
                    self.move.stage(self.offer.offer_id, "s0", "move", now=NOW)
                else:
                    self.cancel.stage(self.booking_id, "cancel", now=NOW)
                return operation, "staged"
            except (AdvanceRejected, CancelRejected):
                return operation, "rejected"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, ("move", "cancel")))
        self.assertCountEqual([state for _, state in results], ["staged", "rejected"])
        operation = next(op for op, state in results if state == "staged")
        self.child(operation, operation)
        self.assertEqual(self.provider.revision(self.calendar_id), 2)
        self.assertLessEqual(len(self.provider.events(self.calendar_id)), 1)
        self.assertEqual(inspect_agenda(self.local())["issues"], {})


if __name__ == "__main__":
    unittest.main()
