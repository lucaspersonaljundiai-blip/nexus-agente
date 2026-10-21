"""Adversarial offline tests of tenant-scoped internal cost reservations."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest

from nexus_adaptacao.message_cost_ledger import MessageCostLedger


def op(number):
    return "op-" + format(number, "032x")


class CostLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "ledger.db"
        self.ledger = MessageCostLedger(self.path)

    def reserve(self, n=1, **changes):
        data = dict(clinic_id="clinicA",month="2026-10",intent_id=op(n),
                    estimated_brl="0.500000",monthly_cap_brl="1.000000")
        data.update(changes)
        return self.ledger.reserve(**data)

    def settle(self, n=1, **changes):
        data = dict(clinic_id="clinicA",intent_id=op(n),
                    actual_brl="0.400000",authenticated_receipt=True)
        data.update(changes)
        return self.ledger.settle(**data)

    def summary(self, clinic="clinicA", month="2026-10"):
        return self.ledger.month_summary(clinic_id=clinic,month=month)

    def test_no_budget_or_patient_before_reservation(self):
        data=self.summary()
        self.assertIsNone(data["monthly_cap_brl"])
        self.assertEqual(data["used_brl"], "0.000000")
        self.assertEqual(data["patients_billed"], 0)

    def test_reservation_consumes_cap_but_sends_nothing(self):
        data=self.reserve()
        self.assertTrue(data["allowed"])
        self.assertEqual(data["sends_performed"],0)
        self.assertEqual(self.summary()["remaining_brl"],"0.500000")

    def test_two_reservations_exact_cap_succeed(self):
        self.assertTrue(self.reserve(1)["allowed"])
        self.assertTrue(self.reserve(2)["allowed"])
        self.assertEqual(self.summary()["remaining_brl"],"0.000000")

    def test_third_reservation_is_blocked_durably(self):
        self.reserve(1)
        self.reserve(2)
        self.assertFalse(self.reserve(3)["allowed"])
        self.assertEqual(self.summary()["reserved"],2)
        self.assertFalse(self.summary()["production_approved"])

    def test_restart_does_not_reset_monthly_cap(self):
        self.reserve()
        other=MessageCostLedger(self.path)
        self.assertEqual(other.month_summary(clinic_id="clinicA",month="2026-10")["used_brl"],"0.500000")
        self.assertFalse(other.reserve(clinic_id="clinicA",month="2026-10",intent_id=op(7),
                                       estimated_brl="0.600000",
                                       monthly_cap_brl="1.000000")["allowed"])

    def test_replay_is_idempotent(self):
        self.reserve()
        replay=self.reserve()
        self.assertTrue(replay["idempotent"])
        self.assertFalse(replay["allowed"])
        self.assertTrue(replay["replay_blocked"])
        self.assertTrue(replay["manual_review_required"])
        self.assertEqual(self.summary()["reserved"],1)

    def test_two_workers_same_intent_only_first_can_proceed(self):
        from concurrent.futures import ThreadPoolExecutor

        def worker(_):
            return MessageCostLedger(self.path).reserve(
                clinic_id="clinicA", month="2026-10", intent_id=op(1),
                estimated_brl="0.500000", monthly_cap_brl="1.000000")

        with ThreadPoolExecutor(max_workers=8) as pool:
            decisions = list(pool.map(worker, range(20)))
        self.assertEqual(sum(bool(x["allowed"]) for x in decisions), 1)
        self.assertEqual(sum(bool(x["replay_blocked"])
                             for x in decisions if x["idempotent"]), 19)
        self.assertEqual(self.summary()["used_brl"], "0.500000")

    def test_replayed_reservation_after_restart_never_authorizes(self):
        self.assertTrue(self.reserve()["allowed"])
        restarted = MessageCostLedger(self.path)
        replay = restarted.reserve(
            clinic_id="clinicA", month="2026-10", intent_id=op(1),
            estimated_brl="0.500000", monthly_cap_brl="1.000000")
        self.assertFalse(replay["allowed"])
        self.assertTrue(replay["replay_blocked"])
        self.assertEqual(self.summary()["reserved"], 1)

    def test_replayed_settled_intent_cannot_allow_dispatch(self):
        self.reserve()
        self.settle()
        replay = self.reserve()
        self.assertFalse(replay["allowed"])
        self.assertEqual(replay["state"], "settled")
        self.assertFalse(replay["manual_review_required"])

    def test_replayed_uncertain_intent_cannot_allow_dispatch(self):
        self.reserve()
        self.ledger.hold_uncertain(clinic_id="clinicA", intent_id=op(1))
        replay = self.reserve()
        self.assertFalse(replay["allowed"])
        self.assertTrue(replay["manual_review_required"])
        self.assertEqual(replay["state"], "review_required")

    def test_replay_changes_are_rejected(self):
        self.reserve()
        for changed in ({"estimated_brl":"0.400000"},
                        {"month":"2026-11"}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.reserve(**changed)
        self.assertEqual(self.summary()["used_brl"],"0.500000")

    def test_existing_month_cap_is_immutable(self):
        self.reserve()
        with self.assertRaises(ValueError):
            self.reserve(2,monthly_cap_brl="5.000000")
        self.assertEqual(self.summary()["monthly_cap_brl"],"1.000000")

    def test_billable_unit_never_becomes_message_count(self):
        self.reserve()
        self.settle()
        data=self.summary()
        self.assertEqual(data["patients_billed"],0)
        self.assertFalse(data["customer_charged_per_message"])
        self.assertFalse(data["customer_charged_per_professional"])
        self.assertEqual(data["messages_sent_here"],0)

    def test_settlement_releases_unused_reservation_capacity(self):
        self.reserve()
        response=self.settle(actual_brl="0.100000")
        self.assertFalse(response["over_reserved_estimate"])
        self.assertEqual(self.summary()["used_brl"],"0.100000")
        self.assertTrue(self.reserve(2,estimated_brl="0.900000")["allowed"])

    def test_settlement_observed_cost_above_estimate(self):
        self.reserve()
        response=self.settle(actual_brl="0.700000")
        self.assertTrue(response["over_reserved_estimate"])
        self.assertFalse(response["over_monthly_cap"])
        self.assertEqual(self.summary()["used_brl"],"0.700000")

    def test_actual_cost_over_cap_is_reported_not_lost(self):
        self.reserve()
        response=self.settle(actual_brl="2.100000")
        self.assertTrue(response["over_monthly_cap"])
        self.assertTrue(response["human_review_required"])
        self.assertEqual(self.summary()["used_brl"],"2.100000")
        self.assertTrue(self.summary()["over_cap"])
        self.assertFalse(self.reserve(2)["allowed"])

    def test_unverified_receipt_cannot_settle(self):
        self.reserve()
        for verified in (False,None,1,"true"):
            with self.subTest(verified=verified),self.assertRaises(PermissionError):
                self.settle(authenticated_receipt=verified)
        self.assertEqual(self.summary()["settled"],0)

    def test_settlement_replay_same_amount_is_safe(self):
        self.reserve()
        self.settle()
        self.assertTrue(self.settle()["idempotent"])
        self.assertEqual(self.summary()["settled"],1)

    def test_settlement_conflict_cannot_overwrite_accounting(self):
        self.reserve()
        self.settle()
        with self.assertRaises(ValueError):
            self.settle(actual_brl="0.900000")
        self.assertEqual(self.summary()["used_brl"],"0.400000")

    def test_cannot_settle_nonexistent_or_other_tenant(self):
        self.reserve()
        with self.assertRaises(LookupError):
            self.settle(2)
        with self.assertRaises(LookupError):
            self.settle(clinic_id="clinicB")

    def test_tenant_isolation_of_identical_operation_ids(self):
        self.reserve()
        self.reserve(clinic_id="clinicB")
        self.settle()
        self.assertEqual(self.summary("clinicA")["used_brl"],"0.400000")
        self.assertEqual(self.summary("clinicB")["used_brl"],"0.500000")

    def test_months_are_isolated_with_global_replay_protection(self):
        self.reserve()
        self.reserve(2,month="2026-11")
        self.assertEqual(self.summary(month="2026-11")["reserved"],1)
        with self.assertRaises(ValueError):
            self.reserve(1,month="2026-11")

    def test_release_requires_verified_negative_provider_result(self):
        self.reserve()
        for evidence in (False,None,1):
            with self.subTest(evidence=evidence),self.assertRaises(PermissionError):
                self.ledger.release(clinic_id="clinicA",intent_id=op(1),
                                    provider_confirmed_not_sent=evidence)
        self.assertEqual(self.summary()["reserved"],1)

    def test_proven_unsent_reservation_returns_cost(self):
        self.reserve()
        result=self.ledger.release(clinic_id="clinicA",intent_id=op(1),
                                   provider_confirmed_not_sent=True)
        self.assertFalse(result["idempotent"])
        self.assertEqual(self.summary()["used_brl"],"0.000000")
        self.assertTrue(self.reserve(2,estimated_brl="1.000000")["allowed"])

    def test_release_replay_does_not_double_credit(self):
        self.reserve()
        self.ledger.release(clinic_id="clinicA",intent_id=op(1),
                            provider_confirmed_not_sent=True)
        self.assertTrue(self.ledger.release(clinic_id="clinicA",intent_id=op(1),
                           provider_confirmed_not_sent=True)["idempotent"])
        self.assertFalse(self.reserve(1)["allowed"])

    def test_settled_reservation_cannot_be_released(self):
        self.reserve()
        self.settle()
        with self.assertRaises(ValueError):
            self.ledger.release(clinic_id="clinicA",intent_id=op(1),
                                provider_confirmed_not_sent=True)

    def test_uncertain_delivery_quarantined_across_restart(self):
        self.reserve()
        result=self.ledger.hold_uncertain(clinic_id="clinicA",intent_id=op(1))
        self.assertEqual(result["state"],"review_required")
        self.assertTrue(result["replay_blocked"])
        next_ledger=MessageCostLedger(self.path)
        self.assertEqual(next_ledger.month_summary(clinic_id="clinicA",month="2026-10")["pending_review"],1)
        self.assertFalse(next_ledger.reserve(clinic_id="clinicA",month="2026-10",
                                            intent_id=op(1),estimated_brl="0.500000",
                                            monthly_cap_brl="1.000000")["allowed"])
        with self.assertRaises(ValueError):
            next_ledger.release(clinic_id="clinicA",intent_id=op(1),
                                provider_confirmed_not_sent=True)

    def test_late_attested_receipt_resolves_quarantine(self):
        self.reserve()
        self.ledger.hold_uncertain(clinic_id="clinicA",intent_id=op(1))
        self.assertEqual(self.settle()["state"],"settled")
        self.assertEqual(self.summary()["pending_review"],0)
        self.assertEqual(self.summary()["settled"],1)

    def test_invalid_money_never_rounds_or_updates_budget(self):
        for value in ("nan","Infinity","-1","0.0000001","12.1234567",
                      True,False,None,"broken",0):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.reserve(1,estimated_brl=value)
        self.assertIsNone(self.summary()["monthly_cap_brl"])

    def test_invalid_cap_is_rejected(self):
        for value in (0,-1,"NaN","0.0000001",True,"1000001"):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.reserve(1,monthly_cap_brl=value)

    def test_identity_validation_rejects_phone_patient_and_bad_month(self):
        for overrides in ({"intent_id":"+5511999887766"},
                          {"intent_id":"person@example.com"},
                          {"clinic_id":"clinic A"},
                          {"month":"2026-13"},
                          {"month":"2026-00"}):
            with self.subTest(**overrides),self.assertRaises(ValueError):
                self.reserve(**overrides)

    def test_parallel_reservations_do_not_exceed_one_cap(self):
        def worker(index):
            ledger=MessageCostLedger(self.path)
            return ledger.reserve(clinic_id="clinicA",month="2026-10",
                                  intent_id=op(index),
                                  estimated_brl="0.200000",monthly_cap_brl="1.000000")
        with ThreadPoolExecutor(max_workers=10) as pool:
            replies=list(pool.map(worker,range(1,21)))
        self.assertEqual(sum(result["allowed"] for result in replies),5)
        self.assertEqual(self.summary()["used_brl"],"1.000000")
        self.assertEqual(self.summary()["reserved"],5)

    def test_aggregate_summary_does_not_expose_patient_or_operation_tokens(self):
        self.reserve()
        output=repr(self.summary())
        self.assertNotIn(op(1),output)
        self.assertNotIn("phone",output.lower())
        self.assertNotIn("patient_token",output)
        self.assertIn("simulation_only",output)

    def test_no_external_modules_used_for_send_or_payment(self):
        source=(Path(__file__).resolve().parents[1]/
                "nexus_adaptacao"/"message_cost_ledger.py").read_text()
        for forbidden in ("requests.post(", "urllib.request.urlopen(",
                          "send_message(", "invoice(", "import google",
                          "import openai", "import meta"):
            self.assertNotIn(forbidden,source)

    def test_strict_no_conversion_of_bool_to_cash(self):
        self.assertNotEqual(True, "1.000000")
        for value in (True,False):
            with self.assertRaises(ValueError):
                self.settle(authenticated_receipt=True,actual_brl=value)


if __name__ == "__main__":
    unittest.main()
