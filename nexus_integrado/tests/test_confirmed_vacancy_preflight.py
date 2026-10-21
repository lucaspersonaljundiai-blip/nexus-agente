"""Confirmed mock cancellation must exist durably before vacancy offer preflight."""
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from nexus_adaptacao.availability_contract import CalendarSlot, CalendarView
from nexus_adaptacao.booking_bridge import BookingBridge
from nexus_adaptacao.calendar_saga import CalendarSaga
from nexus_adaptacao.calendar_source_gate import CalendarSource
from nexus_adaptacao.cancel_bridge import CancelBridge, CancelProgress
from nexus_adaptacao.clinic_access import ClinicOperator
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.five_fronts_operational_gate import assess_fictional_patient_offer
from nexus_adaptacao.message_cost_ledger import MessageCostLedger
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import ClientPreference, SimulatedAgenda

TZ=ZoneInfo("America/Sao_Paulo")
NOW=datetime(2026,10,21,8,tzinfo=TZ)
START=datetime(2026,10,23,10,tzinfo=TZ)


def mock_agenda():
    service=[ServiceProfile("svc","physiotherapy",60)]
    professionals=[Practitioner("dr",frozenset({"physiotherapy"}))]
    slots=[
        Slot("slotA","svc","dr","unit",START,START+timedelta(hours=1)),
        Slot("slotB","svc","dr","unit",START+timedelta(hours=1),
             START+timedelta(hours=2)),
    ]
    patients=[
        ClientPreference("p0","svc",True,waiting_for_new_appointment=True),
        ClientPreference("p1","svc",True,waiting_for_new_appointment=True),
    ]
    return SimulatedAgenda(service,professionals,slots,patients)


class VerifiedCancellationPreflightTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.agenda_path=root/"agenda.sqlite"
        provider=SQLiteMockCalendar(root/"provider.sqlite")
        self.saga=CalendarSaga(root/"saga.sqlite",provider)
        self.agenda=DurableAgenda.create(
            self.agenda_path,"clinicA",mock_agenda())
        self.booking=BookingBridge(self.agenda_path,"clinicA",self.saga)
        self.cancel=CancelBridge(self.agenda_path,"clinicA",self.saga)
        initial_offer=self.agenda.create_offer("p0",now=NOW)
        self.original=self.booking.submit(
            initial_offer.offer_id,"slotA","original",now=NOW)
        self.assertEqual(self.original.status,"confirmed")
        self.view=CalendarView("clinicA",NOW,(
            CalendarSlot("slotA","dr",START,START+timedelta(hours=1)),
            CalendarSlot("slotB","dr",START+timedelta(hours=1),
                         START+timedelta(hours=2)),
        ))
        self.source=CalendarSource("clinicA","calA","offline_mock","v1",True,NOW)
        self.operator=ClinicOperator("clinicA","manager",True,True)
        self.ledger=MessageCostLedger(root/"cost.sqlite")
        self.ledger.reserve(clinic_id="clinicA",month="2026-10",
                            intent_id="op-"+"1"*32,
                            estimated_brl="0.010000",monthly_cap_brl="1.000000")
        self.kwargs=dict(
            operator=self.operator,clinic_id="clinicA",view=self.view,
            source=self.source,allowed_calendar_ids=("calA",),
            ledger=self.ledger,now=NOW,month="2026-10",
            expected_message_cost_brl="0.020000",contact_authorized=True,
            request_kind="cancelled_slot",priority="any",
            verified_cancel_bridge=self.cancel,
            cancellation_request_id="cancel-1",
        )

    def evaluate(self, **overrides):
        data=self.kwargs.copy()
        data.update(overrides)
        return assess_fictional_patient_offer(**data)

    def confirm_cancel(self):
        result=self.cancel.submit(
            self.original.booking_id,"cancel-1",now=NOW)
        self.assertEqual((result.status,result.freed_slot_id),
                         ("confirmed","slotA"))

    def test_stage_does_not_unlock_recovered_slot(self):
        self.cancel.stage(self.original.booking_id,"cancel-1",now=NOW)
        out=self.evaluate()
        self.assertEqual(out["blockers"],["cancellation_not_committed"])
        self.assertIsNone(out["mock_menu"])
        self.assertEqual(out["outbound_messages_sent"],0)

    def test_committed_cancel_allows_fictional_recovery_menu(self):
        self.confirm_cancel()
        out=self.evaluate()
        self.assertTrue(out["fictional_options_may_be_displayed"])
        self.assertTrue(out["confirmed_mock_vacancy_rechecked"])
        self.assertTrue(out["does_not_prove_google_cancellation"])
        self.assertIn("slotA",out["mock_menu"]["slot_ids"])
        self.assertEqual(out["google_events_written"],0)
        self.assertEqual(out["patients_billed"],0)

    def test_uncommitted_without_cancel_request_returns_unknown(self):
        out=self.evaluate()
        self.assertEqual(out["blockers"],["cancellation_not_found"])

    def test_wrong_cancel_request_returns_unknown_without_inference(self):
        self.confirm_cancel()
        out=self.evaluate(cancellation_request_id="cancel-other")
        self.assertEqual(out["blockers"],["cancellation_not_found"])

    def test_progress_object_alone_is_not_durable_proof(self):
        fake=CancelProgress("cancel-1","confirmed","original","slotA")
        out=self.evaluate(verified_cancel_bridge=fake)
        self.assertEqual(out["blockers"],["verified_cancellation_bridge_required"])

    def test_missing_bridge_is_blocked(self):
        out=self.evaluate(verified_cancel_bridge=None)
        self.assertEqual(out["blockers"],["verified_cancellation_bridge_required"])

    def test_cross_clinic_bridge_is_rejected(self):
        DurableAgenda.create(self.agenda_path,"clinicB",mock_agenda())
        other=CancelBridge(self.agenda_path,"clinicB",self.saga)
        with self.assertRaises(PermissionError):
            self.evaluate(verified_cancel_bridge=other)

    def test_slot_not_in_current_view_is_blocked(self):
        self.confirm_cancel()
        filtered=CalendarView("clinicA",NOW,(self.view.slots[1],))
        out=self.evaluate(view=filtered)
        self.assertEqual(out["blockers"],["cancellation_slot_not_in_mock_view"])

    def test_same_id_with_wrong_start_or_duration_is_blocked(self):
        self.confirm_cancel()
        malformed=CalendarView("clinicA",NOW,(
            CalendarSlot("slotA","dr",START+timedelta(hours=2),
                         START+timedelta(hours=3)),
            self.view.slots[1],
        ))
        out=self.evaluate(view=malformed)
        self.assertEqual(out["blockers"],["cancellation_slot_not_current"])

    def test_same_slot_id_with_wrong_professional_is_blocked(self):
        self.confirm_cancel()
        malformed=CalendarView("clinicA",NOW,(
            CalendarSlot("slotA","otherprof",START,START+timedelta(hours=1)),
            self.view.slots[1],
        ))
        out=self.evaluate(view=malformed)
        self.assertEqual(out["blockers"],["cancellation_slot_not_current"])

    def test_booking_after_cancellation_makes_vacancy_unavailable(self):
        self.confirm_cancel()
        newer=self.agenda.create_offer("p1",now=NOW)
        result=self.booking.submit(newer.offer_id,"slotA","second",now=NOW)
        self.assertEqual(result.status,"confirmed")
        out=self.evaluate()
        self.assertEqual(out["blockers"],["cancellation_slot_not_current"])

    def test_no_contact_permission_blocks_before_proof_lookup(self):
        self.confirm_cancel()
        out=self.evaluate(contact_authorized=False)
        self.assertEqual(out["blockers"],["patient_contact_not_permitted"])

    def test_unverified_production_google_calendar_still_denied(self):
        self.confirm_cancel()
        with self.assertRaises(PermissionError):
            self.evaluate(source=replace(self.source,provider="google"))

    def test_invalid_request_id_cannot_lookup_other_record(self):
        self.confirm_cancel()
        for request_id in (None,123,""," "):
            with self.subTest(request_id=request_id),self.assertRaises(ValueError):
                self.evaluate(cancellation_request_id=request_id)

    def test_new_booking_cannot_carry_a_cancellation_proof(self):
        self.confirm_cancel()
        with self.assertRaises(ValueError):
            self.evaluate(request_kind="new_booking")

    def test_recovered_slot_check_does_not_change_monthly_budget(self):
        self.confirm_cancel()
        before=self.ledger.month_summary(clinic_id="clinicA",month="2026-10")
        for _ in range(3):
            self.evaluate()
        after=self.ledger.month_summary(clinic_id="clinicA",month="2026-10")
        self.assertEqual(before,after)


if __name__=="__main__":
    unittest.main()
