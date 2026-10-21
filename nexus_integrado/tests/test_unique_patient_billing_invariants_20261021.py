"""NEXUS OFFLINE: unique served patients, not messages or professionals, are billable.

Synthetic IDs only. No paid AI, external providers, invoices or clinic contact.
These cases cover month boundaries, tenant isolation, replay and free observation.
"""
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import sqlite3
import tempfile
import unittest

from nexus_adaptacao.billing import BillingLedger, ClinicPlan, quote


class UniquePatientBillingInvariantsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "billing.sqlite"
        self.ledger = BillingLedger(self.path, hmac_key=b"offline-test-key-" * 3)
        self.plan = ClinicPlan("teste", Decimal("100.00"), 2, Decimal("15.00"))
        self.october = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)

    def delivered(self, patient="patient-A", message="message-A", clinic="clinic-A",
                  instant=None, status="delivered", kind="patient_service_reply"):
        return self.ledger.record_delivery(
            clinic_id=clinic, patient_external_id=patient, message_id=message,
            delivered_at=instant or self.october, status=status,
            message_kind=kind)

    def test_01_first_delivered_service_counts_even_without_appointment(self):
        result = self.delivered()
        self.assertTrue(result["counted"])
        self.assertEqual(result["reason"], "new_patient")
        self.assertEqual(self.ledger.count("clinic-A", "2026-10"), 1)
        self.assertTrue(result["simulation_only"])

    def test_02_twenty_messages_to_one_person_still_count_one(self):
        for n in range(20):
            result = self.delivered(message="msg-%02d" % n)
            self.assertEqual(result["counted"], n == 0)
        self.assertEqual(self.ledger.count("clinic-A", "2026-10"), 1)

    def test_03_identical_receipt_replay_does_not_add_patient(self):
        self.delivered()
        result = self.delivered(status="read")
        self.assertFalse(result["counted"])
        self.assertEqual(result["reason"], "duplicate_message")
        self.assertEqual(self.ledger.count("clinic-A", "2026-10"), 1)

    def test_04_reused_message_for_different_person_is_rejected(self):
        self.delivered()
        with self.assertRaises(ValueError):
            self.delivered(patient="patient-B")
        self.assertEqual(self.ledger.count("clinic-A", "2026-10"), 1)

    def test_05_same_message_id_in_another_clinic_is_isolated(self):
        self.assertTrue(self.delivered()["counted"])
        self.assertTrue(self.delivered(clinic="clinic-B")["counted"])
        self.assertEqual(self.ledger.count("clinic-A", "2026-10"), 1)
        self.assertEqual(self.ledger.count("clinic-B", "2026-10"), 1)

    def test_06_two_patients_with_same_month_are_two_attendances(self):
        self.delivered()
        self.delivered(patient="patient-B", message="message-B")
        self.assertEqual(self.ledger.count("clinic-A", "2026-10"), 2)

    def test_07_only_delivered_or_read_service_replies_count(self):
        for n, (status, kind) in enumerate((
            ("sent", "patient_service_reply"),
            ("failed", "patient_service_reply"),
            ("pending", "patient_service_reply"),
            ("delivered", "appointment_reminder"),
            ("read", "marketing"),
            ("delivered", "internal_handoff"),
        )):
            result = self.delivered(patient="patient-%d" % n,
                                    message="ignored-%d" % n,
                                    status=status, kind=kind)
            self.assertFalse(result["counted"])
        self.assertEqual(self.ledger.count("clinic-A", "2026-10"), 0)

    def test_08_brazil_month_boundary_uses_sao_paulo_not_utc(self):
        october_local = datetime(2026, 11, 1, 1, 30, tzinfo=timezone.utc)
        november_local = datetime(2026, 11, 1, 3, 1, tzinfo=timezone.utc)
        self.assertEqual(self.delivered(instant=october_local)["month"], "2026-10")
        self.assertEqual(self.delivered(message="message-B", instant=november_local)["month"], "2026-11")
        self.assertEqual(self.ledger.count("clinic-A", "2026-10"), 1)
        self.assertEqual(self.ledger.count("clinic-A", "2026-11"), 1)

    def test_09_reopening_db_does_not_reset_patient_meter(self):
        self.delivered()
        other = BillingLedger(self.path, hmac_key=b"offline-test-key-" * 3)
        self.assertEqual(other.count("clinic-A", "2026-10"), 1)
        out = other.record_delivery(
            clinic_id="clinic-A", patient_external_id="patient-A",
            message_id="message-other", delivered_at=self.october,
            status="delivered", message_kind="patient_service_reply")
        self.assertFalse(out["counted"])
        self.assertEqual(other.count("clinic-A", "2026-10"), 1)

    def test_10_only_hmac_digests_reach_sqlite(self):
        self.delivered(patient="synthetic-private-ID", message="message-A")
        with sqlite3.connect(self.path) as db:
            entry = db.execute("SELECT patient_digest FROM patients_served").fetchone()[0]
        self.assertNotIn("synthetic-private-ID", entry)
        self.assertEqual(len(entry), 64)

    def test_11_plan_with_two_included_patients_charges_one_extra_only(self):
        self.ledger.lock_month("clinic-A", "2026-10", self.plan)
        for n in range(3):
            self.delivered(patient="patient-%d" % n, message="message-%d" % n)
        report = self.ledger.monthly_summary("clinic-A", "2026-10")
        self.assertEqual(report["patients_served"], 3)
        self.assertEqual(report["excess_patients"], 1)
        self.assertEqual(report["total_brl"], "115.00")

    def test_12_repeated_messages_do_not_trigger_excess(self):
        self.ledger.lock_month("clinic-A", "2026-10", self.plan)
        for n in range(10):
            self.delivered(message="message-%d" % n)
        report = self.ledger.monthly_summary("clinic-A", "2026-10")
        self.assertEqual(report["excess_patients"], 0)
        self.assertEqual(report["total_brl"], "100.00")

    def test_13_monthly_plan_snapshot_cannot_be_repriced_after_lock(self):
        self.ledger.lock_month("clinic-A", "2026-10", self.plan)
        with self.assertRaises(ValueError):
            self.ledger.lock_month("clinic-A", "2026-10",
                                   ClinicPlan("teste", Decimal("110.00"),
                                              2, Decimal("15.00")))

    def test_14_observation_month_never_invoices_in_quote(self):
        proposal = quote(self.plan, 5, observation=True)
        self.assertEqual(proposal["total_brl"], "0.00")
        self.assertEqual(proposal["excess_patients"], 3)
        self.assertTrue(proposal["simulation_only"])

    def test_15_no_quote_is_available_without_locked_month_contract(self):
        self.delivered()
        with self.assertRaises(LookupError):
            self.ledger.monthly_summary("clinic-A", "2026-10")

    def test_16_prototype_never_counts_status_or_message_as_extra_patient(self):
        self.delivered()
        self.delivered(message="message-B", status="read")
        self.delivered(message="message-C", kind="appointment_reminder")
        self.assertEqual(self.ledger.count("clinic-A", "2026-10"), 1)


if __name__ == "__main__":
    unittest.main()
