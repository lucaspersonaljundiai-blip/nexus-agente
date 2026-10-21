"""NEXUS hardening: replay-safe selection, page-bounded menu and sales gates.

All inputs are fictional; no provider calls, patient identities or outgoing messages.
"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nexus_adaptacao.availability_contract import (
    CalendarSlot, CalendarView, preference_options, slots_for_choice,
    seal_slot_selection, revalidate_slot_selection,
)
from nexus_adaptacao.billing import ClinicPlan
from nexus_adaptacao.clinic_economics import plan_operating_budget
from nexus_adaptacao.five_fronts_demo import coordinate_fictional_demo
from nexus_adaptacao.founder_offer import founder_simulation
from nexus_adaptacao.lead_pipeline import B2BLead
from nexus_adaptacao.lead_qualification import ClinicProfile
from nexus_adaptacao.aggregate_metrics import PeriodTotals
from nexus_adaptacao.calendar_source_gate import CalendarSource

NOW = datetime(2026, 10, 21, 13, 0, tzinfo=timezone.utc)
KEY = b"fictional-32-plus-byte-secret-for-tests-only"
PLAN = ClinicPlan("fictional", Decimal("500.00"), 200, Decimal("2.00"))


def slot(i, start):
    return CalendarSlot("slot"+str(i), "prof"+str(i), start, start+timedelta(minutes=60))


def cal(*, n=1, at=NOW, same_day=True):
    opts = tuple(slot(i, NOW+timedelta(hours=1) if same_day else
                      NOW+timedelta(days=i, hours=1)) for i in range(n))
    return CalendarView("clinic_a", at, opts)


def quote_budget():
    return plan_operating_budget(
        plan=PLAN, expected_patients=150, expected_messages_per_patient="5",
        provider_per_message_brl=".01", ai_per_patient_brl=".05",
        infra_brl="10", support_brl="25", tax_rate=".1",
        monthly_variable_cost_cap_brl="100",
    )


def demo(**kwargs):
    args = dict(clinic_id="clinic_a", view=cal(),
        source=CalendarSource("clinic_a", "calendar_mock", "offline_mock", "revision1",
                              True, NOW, False),
        allowed_calendar_ids=("calendar_mock",),
        profile=ClinicProfile("fisioterapia", 250, 3, True, True, True, True),
        lead=B2BLead("clinic_a", business_contact_permission=True,
                     diagnosed_problem=True, readiness_for_pilot=True),
        agenda_totals=PeriodTotals(100, 70, 20, 10, 25, 12, 8, 5, 0),
        budget=quote_budget(), now=NOW)
    args.update(kwargs)
    return coordinate_fictional_demo(**args)


class HardenedAvailabilityTests(unittest.TestCase):
    def token(self, first_view=None, when=NOW):
        view=first_view if first_view is not None else cal()
        return seal_slot_selection(view, slot_id="slot0",
                                   patient_reference="fictional_patient",
                                   now=when, secret=KEY)

    def check(self, token, refreshed_view, now):
        return revalidate_slot_selection(
            token, refreshed_view, patient_reference="fictional_patient",
            now=now, secret=KEY)

    def test_same_snapshot_reused_is_rejected(self):
        with self.assertRaises(ValueError):
            self.check(self.token(), cal(), NOW+timedelta(seconds=20))

    def test_newer_than_original_but_before_click_is_rejected(self):
        token=self.token(when=NOW+timedelta(seconds=20))
        with self.assertRaises(ValueError):
            self.check(token, cal(at=NOW+timedelta(seconds=15)),
                       NOW+timedelta(seconds=25))

    def test_after_click_new_snapshot_passes_without_booking(self):
        data=self.check(self.token(), cal(at=NOW+timedelta(seconds=45)),
                        NOW+timedelta(seconds=45))
        self.assertTrue(data["first_click_valid"])
        self.assertFalse(data["booking_confirmed"])
        self.assertFalse(data["external_calendar_revalidated_by_this_module"])

    def test_expired_token_is_rejected_even_if_refreshed(self):
        token=seal_slot_selection(cal(), slot_id="slot0",
                                  patient_reference="fictional_patient",
                                  now=NOW, secret=KEY, lifetime_seconds=30)
        with self.assertRaises(ValueError):
            self.check(token, cal(at=NOW+timedelta(seconds=31)),
                       NOW+timedelta(seconds=31))

    def test_future_read_does_not_claim_booking(self):
        # Clock-skew acceptance in fresh snapshot can never become a booking.
        data=self.check(self.token(), cal(at=NOW+timedelta(seconds=20)),
                        NOW+timedelta(seconds=10))
        self.assertFalse(data["booking_confirmed"])

    def test_calendar_slot_count_bounded(self):
        first=slots_for_choice(cal(n=14), now=NOW, mode="any",
                                chosen="priority.any", page=0)
        second=slots_for_choice(cal(n=14), now=NOW, mode="any",
                                 chosen="priority.any", page=1)
        self.assertEqual(first["kind"], "list")
        self.assertEqual(first["total_matching_slots"],14)
        expected = sorted(f"slot{i}" for i in range(14))
        self.assertEqual(first["slot_ids"], expected[:8])
        self.assertEqual(second["slot_ids"], expected[8:])
        self.assertTrue(set(first["slot_ids"]).isdisjoint(second["slot_ids"]))

    def test_navigation_is_not_a_booking_option(self):
        data=slots_for_choice(cal(n=14),now=NOW,mode="any",
                              chosen="priority.any",page=0)
        self.assertNotIn(data["navigation_ids"]["next"],data["slot_ids"])
        self.assertFalse(data["booking_performed"])

    def test_invalid_page_fails(self):
        with self.assertRaises(ValueError):
            slots_for_choice(cal(n=14),now=NOW,mode="any",
                             chosen="priority.any",page=50)

    def test_day_poll_can_navigate_to_second_page(self):
        first=preference_options(cal(n=12,same_day=False),now=NOW,mode="day",page=0)
        second=preference_options(cal(n=12,same_day=False),now=NOW,mode="day",page=1)
        self.assertEqual(len(first["choice_ids"]),8)
        self.assertEqual(len(second["choice_ids"]),4)
        self.assertTrue(set(first["choice_ids"]).isdisjoint(second["choice_ids"]))


class HardenedBusinessTests(unittest.TestCase):
    def test_budget_mismatch_risks_requires_review(self):
        budget=quote_budget()
        budget["review_required"]=True
        with self.assertRaises(ValueError):
            demo(budget=budget)

    def test_warning_present_with_review_false_is_rejected(self):
        budget=quote_budget()
        budget["warning_codes"]=["above_variable_cost_cap"]
        with self.assertRaises(ValueError):
            demo(budget=budget)

    def test_nonfinite_revenue_rejected(self):
        for wrong in ("NaN", "Infinity", "-1", "wrong"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                budget=quote_budget()
                budget["monthly_revenue_brl"]=wrong
                demo(budget=budget)

    def test_realistic_financial_budget_still_allows_fictional_demo(self):
        result=demo()
        self.assertFalse(result["billing"]["invoice_issued"])
        self.assertEqual(result["billing"]["estimated_monthly_revenue_brl"],"500.00")

    def test_founder_offer_blocks_disqualified_lead(self):
        lead=B2BLead("old_lead", stage="disqualified", business_contact_permission=True)
        with self.assertRaises(PermissionError):
            founder_simulation(lead=lead, founder_position=1, plan=PLAN,
                               projected_unique_patients=120, paid_month_number=1)

    def test_founder_offer_blocks_already_contracted(self):
        lead=B2BLead("existing", stage="contracted", business_contact_permission=True)
        with self.assertRaises(PermissionError):
            founder_simulation(lead=lead, founder_position=1, plan=PLAN,
                               projected_unique_patients=120, paid_month_number=1)

    def test_qualified_founder_is_still_only_a_simulation(self):
        lead=B2BLead("new_lead", business_contact_permission=True)
        result=founder_simulation(lead=lead, founder_position=1, plan=PLAN,
                                  projected_unique_patients=120, paid_month_number=1)
        self.assertFalse(result["outreach_sent"])
        self.assertFalse(result["billing_activated"])

    def test_stale_mock_calendar_does_not_make_integration_real(self):
        with self.assertRaises(ValueError):
            demo(view=cal(at=NOW-timedelta(minutes=6)))

    def test_google_provider_claim_cannot_pass_mock_demo(self):
        real_claim=CalendarSource("clinic_a", "calendar_mock", "google",
                                  "revision1", True, NOW, False)
        with self.assertRaises(PermissionError):
            demo(source=real_claim)


if __name__ == "__main__":
    unittest.main()
