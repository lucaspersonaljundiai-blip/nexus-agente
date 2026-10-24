import unittest
from trinity_e2e_evidence_gate import validate_evidence_form

def rows():
    return [dict(run_id="run1",gate=f"G{i:02d}",status="NÃO EXECUTADO",
        deployed_sha="",evidence_ref="",evidence_digest="",producer="",
        reviewer="",review_ref="") for i in range(1,11)]

class EvidenceContractTests(unittest.TestCase):
    def test_pending_does_not_promote(self):
        self.assertEqual(validate_evidence_form(rows(),"run1"),())
    def test_one_complete_pass(self):
        x=rows();x[0].update(status="PASSOU",deployed_sha="sha",evidence_ref="log",
            evidence_digest="digest",producer="skynet",reviewer="engenheiro",review_ref="review")
        self.assertEqual(validate_evidence_form(x,"run1"),("G01",))
    def test_mixed_run_rejected(self):
        x=rows();x[3]["run_id"]="run2"
        with self.assertRaisesRegex(ValueError,"mixed"):validate_evidence_form(x,"run1")
    def test_duplicate_gate_rejected(self):
        x=rows();x[1]["gate"]="G01"
        with self.assertRaisesRegex(ValueError,"duplicate"):validate_evidence_form(x,"run1")
    def test_missing_evidence_rejected(self):
        x=rows();x[0]["status"]="PASSOU"
        with self.assertRaisesRegex(ValueError,"missing"):validate_evidence_form(x,"run1")
    def test_same_reviewer_rejected(self):
        x=rows();x[0].update(status="PASSOU",deployed_sha="sha",evidence_ref="log",
            evidence_digest="digest",producer="same",reviewer="same",review_ref="review")
        with self.assertRaisesRegex(ValueError,"independent"):validate_evidence_form(x,"run1")
    def test_unknown_gate_rejected(self):
        x=rows();x[9]["gate"]="G11"
        with self.assertRaisesRegex(ValueError,"unknown"):validate_evidence_form(x,"run1")
    def test_extra_record_rejected(self):
        with self.assertRaisesRegex(ValueError,"ten"):validate_evidence_form(rows()+rows()[:1],"run1")

if __name__=="__main__":unittest.main()
