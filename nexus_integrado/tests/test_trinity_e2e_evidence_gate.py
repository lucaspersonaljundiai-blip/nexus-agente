import unittest
from trinity_e2e_evidence_gate import validate_evidence_form


def rows():
    return [dict(run_id="run1", gate=f"G{i:02d}", status="NÃO EXECUTADO",
                 deployed_sha="", evidence_ref="", evidence_digest="", producer="",
                 reviewer="", review_ref="") for i in range(1, 11)]


def declared_pass(row, sha="a" * 40, producer="skynet", reviewer="engenheiro"):
    row.update(status="PASSOU", deployed_sha=sha, evidence_ref="log",
               evidence_digest="digest", producer=producer, reviewer=reviewer,
               review_ref="review")


class EvidenceContractTests(unittest.TestCase):
    def test_pending_does_not_promote(self):
        self.assertEqual(validate_evidence_form(rows(), "run1"), ())

    def test_one_complete_pass(self):
        x = rows()
        declared_pass(x[0])
        self.assertEqual(validate_evidence_form(x, "run1"), ("G01",))

    def test_mixed_run_rejected(self):
        x = rows()
        x[3]["run_id"] = "run2"
        with self.assertRaisesRegex(ValueError, "mixed run_id"):
            validate_evidence_form(x, "run1")

    def test_duplicate_gate_rejected(self):
        x = rows()
        x[1]["gate"] = "G01"
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate_evidence_form(x, "run1")

    def test_missing_evidence_rejected(self):
        x = rows()
        x[0]["status"] = "PASSOU"
        with self.assertRaisesRegex(ValueError, "missing"):
            validate_evidence_form(x, "run1")

    def test_same_reviewer_rejected(self):
        x = rows()
        declared_pass(x[0], producer="same", reviewer="same")
        with self.assertRaisesRegex(ValueError, "independent"):
            validate_evidence_form(x, "run1")

    def test_unknown_gate_rejected(self):
        x = rows()
        x[9]["gate"] = "G11"
        with self.assertRaisesRegex(ValueError, "unknown"):
            validate_evidence_form(x, "run1")

    def test_extra_record_rejected(self):
        with self.assertRaisesRegex(ValueError, "ten"):
            validate_evidence_form(rows() + rows()[:1], "run1")

    def test_reviewer_trailing_whitespace_rejected(self):
        x = rows()
        declared_pass(x[0], producer="same", reviewer="same ")
        with self.assertRaisesRegex(ValueError, "noncanonical reviewer"):
            validate_evidence_form(x, "run1")

    def test_producer_leading_whitespace_rejected(self):
        x = rows()
        declared_pass(x[0], producer=" skynet", reviewer="engenheiro")
        with self.assertRaisesRegex(ValueError, "noncanonical producer"):
            validate_evidence_form(x, "run1")

    def test_case_variant_identity_rejected(self):
        x = rows()
        declared_pass(x[0], producer="Same", reviewer="same")
        with self.assertRaisesRegex(ValueError, "independent"):
            validate_evidence_form(x, "run1")

    def test_uniform_sha_is_only_structural_acceptance(self):
        x = rows()
        for row in x:
            declared_pass(row, sha="A" * 40)
        self.assertEqual(len(validate_evidence_form(x, "run1")), 10)
        # This is NOT an E2E PASS: all refs and reviewer names are unverified.

    def test_one_divergent_sha_rejected(self):
        x = rows()
        for row in x:
            declared_pass(row, sha="A" * 40)
        x[5]["deployed_sha"] = "B" * 40
        with self.assertRaisesRegex(ValueError, "mixed deployed_sha"):
            validate_evidence_form(x, "run1")

    def test_sha_case_variants_equal(self):
        x = rows()
        declared_pass(x[0], sha="A" * 40)
        declared_pass(x[1], sha="a" * 40)
        self.assertEqual(validate_evidence_form(x, "run1"), ("G01", "G02"))

    def test_sha_padded_rejected(self):
        x = rows()
        declared_pass(x[0], sha="a" * 40 + " ")
        with self.assertRaisesRegex(ValueError, "noncanonical deployed_sha"):
            validate_evidence_form(x, "run1")

    def test_target_run_id_padding_rejected(self):
        x = rows()
        for row in x:
            row["run_id"] = "run1 "
        with self.assertRaisesRegex(ValueError, "noncanonical target"):
            validate_evidence_form(x, "run1 ")


    def test_failed_gate_with_different_declared_sha_rejected(self):
        x = rows()
        declared_pass(x[0], sha="a" * 40)
        x[1].update(status="FALHOU", deployed_sha="b" * 40)
        with self.assertRaisesRegex(ValueError, "mixed deployed_sha"):
            validate_evidence_form(x, "run1")

    def test_unexecuted_gate_with_different_declared_sha_rejected(self):
        x = rows()
        declared_pass(x[0], sha="a" * 40)
        x[1]["deployed_sha"] = "b" * 40
        with self.assertRaisesRegex(ValueError, "mixed deployed_sha"):
            validate_evidence_form(x, "run1")

    def test_nonpass_gate_same_sha_is_not_promoted(self):
        x = rows()
        x[0].update(status="FALHOU", deployed_sha="A" * 40)
        declared_pass(x[1], sha="a" * 40)
        self.assertEqual(validate_evidence_form(x, "run1"), ("G02",))

    def test_pending_gate_without_sha_still_allowed(self):
        x = rows()
        declared_pass(x[0])
        self.assertEqual(validate_evidence_form(x, "run1"), ("G01",))

    def test_failed_gate_noncanonical_sha_rejected(self):
        x = rows()
        x[0].update(status="FALHOU", deployed_sha="a" * 40 + " ")
        with self.assertRaisesRegex(ValueError, "noncanonical deployed_sha"):
            validate_evidence_form(x, "run1")

    def test_failed_gate_nonstring_sha_rejected(self):
        x = rows()
        x[0].update(status="FALHOU", deployed_sha=123)
        with self.assertRaisesRegex(ValueError, "noncanonical deployed_sha"):
            validate_evidence_form(x, "run1")


if __name__ == "__main__":
    unittest.main()
