"""NEXUS Patrocinios: verificar fonte, política de anúncios e não-contato."""
import unittest
from nexus_adaptacao.sponsor_prospect_agent import (
    initial_shortlist,ad_policy_snapshot,Prospect,
)


class SponsorAgentTests(unittest.TestCase):
    def test_official_prospects_are_not_claimed_sponsors(self):
        rows=initial_shortlist()
        self.assertGreaterEqual(len(rows),5)
        self.assertTrue(all(x["official_source"].startswith("https://")
                            for x in rows))
        self.assertTrue(all(x["sponsorship_interest_confirmed"] is False
                            for x in rows))
        self.assertTrue(all(x["requires_human_approval_for_contact"]
                            for x in rows))

    def test_forbids_patient_ad_targeting(self):
        rules=ad_policy_snapshot()
        self.assertFalse(rules["patient_health_data_for_ad_targeting"])
        self.assertFalse(rules["patient_contact_info_shared"])
        self.assertFalse(rules["auto_send_messages"])
        self.assertFalse(rules["auto_sign_contracts"])
        self.assertFalse(rules["paid_research_credits_allowed"])
        self.assertIn("patient_whatsapp",rules["excluded_surfaces"])
        self.assertIn("clinical_briefing",rules["excluded_surfaces"])

    def test_prevent_malicious_external_source(self):
        with self.assertRaises(ValueError):
            Prospect("Empresa","materiais_odontologicos",
                     "http://example.test","why",5,5,"2026-10-22")
        with self.assertRaises(ValueError):
            Prospect("Empresa","materiais_odontologicos",
                     "https://user:pass@example.test","why",5,5,"2026-10-22")

    def test_cannot_fabricate_contacted_state(self):
        with self.assertRaises(PermissionError):
            Prospect("Empresa","materiais_odontologicos",
                     "https://example.test","why",5,5,"2026-10-22",
                     "contacted")


if __name__=="__main__":
    unittest.main()
