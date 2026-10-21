"""OFFLINE regressions: two patients must never claim one recovered vacancy.

No WhatsApp, Google Calendar, billing or real patient data is used.
"""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier
from zoneinfo import ZoneInfo

from nexus_adaptacao.booking_bridge import BookingBridge, BridgeRejected, BridgeInterruption
from nexus_adaptacao.calendar_saga import CalendarSaga
from nexus_adaptacao.cancel_bridge import CancelBridge
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.integrity import inspect_agenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import ClientPreference, SimulatedAgenda


TZ = ZoneInfo("America/Sao_Paulo")
NOW = datetime(2026, 10, 20, 8, tzinfo=TZ)
START = datetime(2026, 10, 23, 10, tzinfo=TZ)


def fixture(*, duplicate_slot=False):
    service = ServiceProfile("svc", "physiotherapy", 60)
    professional = Practitioner("professional-a", frozenset({"physiotherapy"}))
    slots = [
        Slot(f"slot-{n}", "svc", "professional-a", "unit-a",
             START + timedelta(hours=n), START + timedelta(hours=n + 1))
        for n in range(5)
    ]
    if duplicate_slot:
        slots.append(Slot("slot-2-alias", "svc", "professional-a", "unit-a",
                          START + timedelta(hours=2), START + timedelta(hours=3)))
    patients = [ClientPreference(f"patient-{n}", "svc", True,
                                 waiting_for_new_appointment=True)
                for n in range(3)]
    return SimulatedAgenda([service], [professional], slots, patients)


class RecoveredSlotConcurrentClaims(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = root / "agenda.sqlite"
        self.provider_path = root / "mock-calendar.sqlite"
        self.saga_path = root / "saga.sqlite"
        self.provider = SQLiteMockCalendar(self.provider_path)
        self.saga = CalendarSaga(self.saga_path, self.provider)
        self.agenda = DurableAgenda.create(self.path, "clinic-a", fixture())
        self.bridge = BookingBridge(self.path, "clinic-a", self.saga)
        original_offer = self.agenda.create_offer("patient-0", now=NOW)
        booked = self.bridge.submit(original_offer.offer_id, "slot-2", "original", now=NOW)
        self.assertEqual(booked.status, "confirmed")
        self.original_booking_id = booked.booking_id
        self.calendar_id = self._calendar_id()
        cancelled = CancelBridge(self.path, "clinic-a", self.saga).submit(
            booked.booking_id, "cancel-original", now=NOW)
        self.assertEqual(cancelled.status, "confirmed")
        self.assertEqual(cancelled.freed_slot_id, "slot-2")
        self.assertEqual(self.provider.revision(self.calendar_id), 2)

    def _calendar_id(self):
        with self.agenda.lock:
            row = self.agenda.lock.db.execute(
                "SELECT command_json FROM booking_bridge WHERE clinic_id=? AND request_id=?",
                ("clinic-a", "original")
            ).fetchone()
        return self.saga._deserialize(row[0]).calendar_id

    def _new_offers(self):
        a = self.agenda.create_offer("patient-1", now=NOW)
        b = self.agenda.create_offer("patient-2", now=NOW)
        self.assertIn("slot-2", a.option_ids)
        self.assertIn("slot-2", b.option_ids)
        return a, b

    def _concurrently_stage(self, jobs):
        gate = Barrier(2)
        def stage(job):
            offer_id, slot_id, request_id = job
            gate.wait(timeout=5)
            bridge = BookingBridge(self.path, "clinic-a", self.saga)
            try:
                return request_id, bridge.stage(offer_id, slot_id, request_id, now=NOW).status
            except BridgeRejected:
                return request_id, "rejected"
        with ThreadPoolExecutor(max_workers=2) as pool:
            return dict(pool.map(stage, jobs))

    def _assert_exactly_one_live_at_freed_time(self):
        live = self.provider.events(self.calendar_id)
        recovered = [row for row in live if row[3] == (START + timedelta(hours=2)).isoformat()]
        self.assertEqual(len(recovered), 1, live)
        agenda = DurableAgenda.open(self.path, "clinic-a")
        active = [booking for booking in agenda.bookings.values()
                  if booking.status == "confirmed" and booking.slot_id == "slot-2"]
        self.assertEqual(len(active), 1)
        self.assertEqual(inspect_agenda(agenda)["status"], "consistent_local_state")

    def test_two_votes_do_not_reserve_freed_slot(self):
        a, b = self._new_offers()
        self.bridge.request(a.offer_id, "slot-2", "req-a", now=NOW)
        self.bridge.request(b.offer_id, "slot-2", "req-b", now=NOW)
        self.assertEqual(self.bridge.summary()["requested"], 2)
        self.assertEqual(DurableAgenda.open(self.path, "clinic-a").internal_holds, {})
        self.assertEqual(self.provider.revision(self.calendar_id), 2)

    def test_parallel_reservations_only_one_patient_gets_hold(self):
        a, b = self._new_offers()
        self.bridge.request(a.offer_id, "slot-2", "req-a", now=NOW)
        self.bridge.request(b.offer_id, "slot-2", "req-b", now=NOW)
        outcome = self._concurrently_stage([
            (a.offer_id, "slot-2", "req-a"),
            (b.offer_id, "slot-2", "req-b")
        ])
        self.assertCountEqual(outcome.values(), ["pending_external", "rejected"])
        self.assertEqual(len(DurableAgenda.open(self.path, "clinic-a").internal_holds), 1)
        self.assertEqual(self.provider.revision(self.calendar_id), 2)
        winner = next(k for k, v in outcome.items() if v == "pending_external")
        loser = next(k for k, v in outcome.items() if v == "rejected")
        self.assertEqual(self.bridge.status(loser).status, "requested")
        self.assertEqual(self.bridge.process(winner).status, "confirmed")
        self.assertEqual(self.bridge.status(loser).status, "requested")
        self._assert_exactly_one_live_at_freed_time()

    def test_second_patient_cannot_claim_pending_external_vacancy(self):
        a, b = self._new_offers()
        self.bridge.stage(a.offer_id, "slot-2", "req-a", now=NOW)
        with self.assertRaises(BridgeRejected):
            self.bridge.stage(b.offer_id, "slot-2", "req-b", now=NOW)
        self.assertEqual(self.bridge.status("req-a").status, "pending_external")
        self.assertEqual(self.provider.revision(self.calendar_id), 2)
        self.assertEqual(DurableAgenda.open(self.path, "clinic-a").active_count(), 0)

    def test_crash_after_simulated_external_commit_prevents_second_patient(self):
        a, b = self._new_offers()
        self.bridge.stage(a.offer_id, "slot-2", "req-a", now=NOW)
        with self.assertRaises(BridgeInterruption):
            self.bridge.process("req-a", interrupt_at="after_saga")
        with self.assertRaises(BridgeRejected):
            BookingBridge(self.path, "clinic-a", self.saga).stage(
                b.offer_id, "slot-2", "req-b", now=NOW)
        rebooted_provider = SQLiteMockCalendar(self.provider_path)
        rebooted = BookingBridge(
            self.path, "clinic-a", CalendarSaga(self.saga_path, rebooted_provider))
        self.assertEqual(rebooted.recover()[0].status, "confirmed")
        self.assertEqual(rebooted.process("req-a").status, "confirmed")
        self._assert_exactly_one_live_at_freed_time()
        self.assertEqual(self.provider.revision(self.calendar_id), 3)

    def test_two_independent_workers_retry_same_winning_request(self):
        a, _ = self._new_offers()
        self.bridge.stage(a.offer_id, "slot-2", "req-a", now=NOW)
        def finish(_):
            instance = BookingBridge(self.path, "clinic-a", self.saga)
            return instance.process("req-a").status
        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(finish, range(8)))
        self.assertEqual(statuses, ["confirmed"] * 8)
        self._assert_exactly_one_live_at_freed_time()
        self.assertEqual(self.provider.revision(self.calendar_id), 3)

    def test_old_staged_request_cannot_be_replayed_as_new_patient(self):
        a, b = self._new_offers()
        self.bridge.stage(a.offer_id, "slot-2", "req-a", now=NOW)
        with self.assertRaises(BridgeRejected):
            self.bridge.stage(b.offer_id, "slot-2", "req-a", now=NOW)
        self.assertEqual(self.bridge.process("req-a").status, "confirmed")
        with self.assertRaises(BridgeRejected):
            self.bridge.stage(b.offer_id, "slot-2", "req-b", now=NOW)
        self._assert_exactly_one_live_at_freed_time()


if __name__ == "__main__":
    unittest.main()
