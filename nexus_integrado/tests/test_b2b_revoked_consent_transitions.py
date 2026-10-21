"""OFFLINE NEXUS: revoked B2B permission must halt a sales pipeline.

No leads contacted, no CRM external state, no financial commitments.
"""
from dataclasses import replace
import unittest

from nexus_adaptacao.lead_pipeline import B2BLead, change_stage, pipeline_totals


def lead(stage="identified", *, permission=True, diagnosed=True, pilot=True):
    return B2BLead("fictional-lead-1", stage=stage,
                   business_contact_permission=permission,
                   diagnosed_problem=diagnosed,
                   readiness_for_pilot=pilot)


class RevokedSalesConsentTests(unittest.TestCase):
    def test_01_permission_required_for_initial_permitted_stage(self):
        with self.assertRaises(PermissionError):
            change_stage(lead(permission=False), "permitted")

    def test_02_permission_required_for_diagnosis_offered(self):
        with self.assertRaises(PermissionError):
            change_stage(lead("permitted",permission=False),"diagnosis_offered")

    def test_03_permission_required_for_diagnosis_completed(self):
        with self.assertRaises(PermissionError):
            change_stage(lead("diagnosis_offered",permission=False),"diagnosis_completed")

    def test_04_permission_required_for_pilot_proposed(self):
        with self.assertRaises(PermissionError):
            change_stage(lead("diagnosis_completed",permission=False),"pilot_proposed")

    def test_05_permission_required_for_pilot_agreed(self):
        with self.assertRaises(PermissionError):
            change_stage(lead("pilot_proposed",permission=False),"pilot_agreed")

    def test_06_permission_required_for_pilot_completed(self):
        with self.assertRaises(PermissionError):
            change_stage(lead("pilot_agreed",permission=False),"pilot_completed")

    def test_07_permission_required_for_contracted(self):
        with self.assertRaises(PermissionError):
            change_stage(lead("pilot_completed",permission=False),"contracted")

    def test_08_disqualification_still_allowed_when_permission_revoked(self):
        for stage in ("identified","permitted","diagnosis_offered",
                      "diagnosis_completed","pilot_proposed","pilot_agreed",
                      "pilot_completed"):
            with self.subTest(stage=stage):
                out=change_stage(lead(stage,permission=False),"disqualified")
                self.assertEqual(out.stage,"disqualified")

    def test_09_disqualified_is_terminal(self):
        with self.assertRaises(ValueError):
            change_stage(lead("disqualified"),"permitted")

    def test_10_same_stage_is_idempotent_and_not_outreach(self):
        candidate=lead("permitted",permission=False)
        self.assertIs(change_stage(candidate,"permitted"),candidate)

    def test_11_diagnosis_revocation_blocks_pilot_proposal(self):
        with self.assertRaises(ValueError):
            change_stage(lead("diagnosis_completed",diagnosed=False),"pilot_proposed")

    def test_12_diagnosis_revocation_blocks_pilot_agreement(self):
        with self.assertRaises(ValueError):
            change_stage(lead("pilot_proposed",diagnosed=False),"pilot_agreed")

    def test_13_diagnosis_revocation_blocks_pilot_completion(self):
        with self.assertRaises(ValueError):
            change_stage(lead("pilot_agreed",diagnosed=False),"pilot_completed")

    def test_14_diagnosis_revocation_blocks_contract_transition(self):
        with self.assertRaises(ValueError):
            change_stage(lead("pilot_completed",diagnosed=False),"contracted")

    def test_15_readiness_revocation_blocks_agreement(self):
        with self.assertRaises(ValueError):
            change_stage(lead("pilot_proposed",pilot=False),"pilot_agreed")

    def test_16_readiness_revocation_blocks_pilot_completion(self):
        with self.assertRaises(ValueError):
            change_stage(lead("pilot_agreed",pilot=False),"pilot_completed")

    def test_17_readiness_revocation_blocks_contract_transition(self):
        with self.assertRaises(ValueError):
            change_stage(lead("pilot_completed",pilot=False),"contracted")

    def test_18_permission_with_current_eligibility_allows_workflow(self):
        candidate=lead()
        for step in ("permitted","diagnosis_offered","diagnosis_completed",
                     "pilot_proposed","pilot_agreed","pilot_completed","contracted"):
            candidate=change_stage(candidate,step)
        self.assertEqual(candidate.stage,"contracted")

    def test_19_permission_revoked_after_pilot_proposal_blocks_agreement(self):
        offered=lead("pilot_proposed")
        withdrawn=replace(offered,business_contact_permission=False)
        with self.assertRaises(PermissionError):
            change_stage(withdrawn,"pilot_agreed")

    def test_20_requalified_pipeline_not_mutated_by_failed_transition(self):
        original=lead("pilot_agreed",pilot=False)
        with self.assertRaises(ValueError):
            change_stage(original,"pilot_completed")
        self.assertEqual(original.stage,"pilot_agreed")
        self.assertFalse(original.readiness_for_pilot)

    def test_21_pipeline_counts_do_not_claim_outreach(self):
        stats=pipeline_totals((lead(), B2BLead("other",stage="permitted",
                                      business_contact_permission=False)))
        self.assertEqual(stats["total"],2)
        self.assertFalse(stats["outreach_performed"])
        self.assertTrue(stats["not_sales_evidence"])

    def test_22_lead_id_never_becomes_patient_identity(self):
        candidate=change_stage(lead(),"permitted")
        self.assertEqual(candidate.lead_id,"fictional-lead-1")
        self.assertFalse(hasattr(candidate,"patient_name"))

    def test_23_b2b_does_not_change_real_contract(self):
        candidate=change_stage(lead("pilot_completed"),"contracted")
        self.assertEqual(candidate.stage,"contracted")
        self.assertFalse(hasattr(candidate,"invoice_issued"))


if __name__=="__main__":
    unittest.main()
