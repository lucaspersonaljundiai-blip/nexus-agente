"""Trinity-only tests for declared witness-label consistency; no providers."""
import contextlib
import io
import json
import hashlib
import tempfile
import unittest
import sys
import types
from unittest.mock import patch
from pathlib import Path

from trinity_witness_correlation import (
    WitnessCorrelationError, audit_correlation_index, _reject_duplicate_keys, main)

SHA_A = "a" * 40
SHA_B = "b" * 40
RUN_A = "run_1234567890abcdef"
RUN_B = "run_fedcba0987654321"


def index(count=2):
    return {
        "schema_version": 1,
        "run_id": RUN_A,
        "deployed_sha": SHA_A,
        "bindings": [
            {"record_index": i, "run_id": RUN_A,
             "deployed_sha": SHA_A, "scenario_id": "initial_01"}
            for i in range(count)
        ],
    }


class WitnessCorrelationTests(unittest.TestCase):
    def assertInvalid(self, count, obj):
        with self.assertRaises(WitnessCorrelationError):
            audit_correlation_index(count, obj)

    def test_two_matching_labels_never_prove_provider_or_e2e(self):
        report = audit_correlation_index(2, index())
        self.assertEqual(report["bound_record_count"], 2)
        self.assertTrue(report["metadata_labels_consistent"])
        self.assertFalse(report["provider_correlation_verified"])
        self.assertFalse(report["automatic_approval_performed"])
        self.assertIn("NO_GO", report["decision"])

    def test_cross_run_is_rejected(self):
        obj = index()
        obj["bindings"][1]["run_id"] = RUN_B
        self.assertInvalid(2, obj)

    def test_cross_deployment_is_rejected(self):
        obj = index()
        obj["bindings"][1]["deployed_sha"] = SHA_B
        self.assertInvalid(2, obj)

    def test_sha_hex_case_is_equivalent(self):
        obj = index()
        obj["bindings"][1]["deployed_sha"] = SHA_A.upper()
        self.assertTrue(audit_correlation_index(2, obj)["metadata_labels_consistent"])

    def test_missing_or_extra_binding_is_rejected(self):
        self.assertInvalid(3, index(2))
        self.assertInvalid(1, index(2))

    def test_duplicate_record_index_is_rejected(self):
        obj = index()
        obj["bindings"][1]["record_index"] = 0
        self.assertInvalid(2, obj)

    def test_out_of_range_and_boolean_record_indices_rejected(self):
        for bad in (-1, 2, True, "1"):
            with self.subTest(bad=bad):
                obj = index()
                obj["bindings"][1]["record_index"] = bad
                self.assertInvalid(2, obj)

    def test_manifest_record_count_rejects_boolean_and_overlimit(self):
        for bad in (True, -1, 101, "2"):
            with self.subTest(bad=bad):
                self.assertInvalid(bad, index())

    def test_reject_unbounded_or_wrong_record_structures(self):
        self.assertInvalid(101, index(101))
        self.assertInvalid(2, [index()])
        obj = index()
        obj["bindings"] = {"0": obj["bindings"][0]}
        self.assertInvalid(2, obj)

    def test_no_free_form_fields_or_patient_data(self):
        obj = index()
        obj["patient_name"] = "synthetic-but-not-allowed"
        self.assertInvalid(2, obj)
        obj = index()
        obj["bindings"][0]["message_text"] = "not allowed"
        self.assertInvalid(2, obj)

    def test_invalid_identifiers_and_shas_rejected(self):
        for field, bad in (("run_id", "short"), ("run_id", "with spaces anywhere"),
                           ("deployed_sha", "truncated"), ("run_id", True),
                           ("deployed_sha", [SHA_A])):
            with self.subTest(field=field, bad=bad):
                obj = index()
                obj[field] = bad
                self.assertInvalid(2, obj)

    def test_scenario_names_may_differ_inside_same_run(self):
        obj = index()
        obj["bindings"][1]["scenario_id"] = "reschedule_01"
        report = audit_correlation_index(2, obj)
        self.assertEqual(report["declared_scenario_count"], 2)
        self.assertIn("NO_GO", report["decision"])

    def test_scenario_id_rejects_untrusted_free_text(self):
        for bad in ("", "patient one", "../../x", "x", 2, "x" * 80):
            with self.subTest(bad=bad):
                obj = index()
                obj["bindings"][0]["scenario_id"] = bad
                self.assertInvalid(2, obj)

    def test_zero_evidence_is_still_no_go(self):
        report = audit_correlation_index(0, index(0))
        self.assertEqual(report["bound_record_count"], 0)
        self.assertIn("NO_GO", report["decision"])

    def test_duplicate_json_properties_are_rejected(self):
        with self.assertRaises(WitnessCorrelationError):
            json.loads('{"run_id":"a","run_id":"b"}',
                       object_pairs_hook=_reject_duplicate_keys)

    def test_cli_with_separately_validated_synthetic_manifest_is_no_go(self):
        # A stub isolates this module's CLI; the upstream PR #62 validation
        # has its own independently reviewed tests, not rerun here.
        validated = types.ModuleType("trinity_acceptance")
        validated.evaluate = lambda value: {"automatic_approval_performed": False}
        with tempfile.TemporaryDirectory() as folder:
            evidence = Path(folder) / "evidence.json"
            sidecar = Path(folder) / "witness.json"
            evidence.write_text(json.dumps({"records": [{}, {}]}), encoding="utf-8")
            sidecar.write_text(json.dumps(index()), encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with patch.dict(sys.modules, {"trinity_acceptance": validated}), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                status = main([str(evidence), str(sidecar)])
            self.assertEqual(status, 0)
            self.assertEqual(errors.getvalue(), "")
            result = json.loads(output.getvalue())
            self.assertEqual(result["decision"], "NO_GO_PENDING_INDEPENDENT_E2E_REVIEW")

    def test_cli_rejects_ambiguous_json_without_echoing_values(self):
        validated = types.ModuleType("trinity_acceptance")
        validated.evaluate = lambda value: None
        with tempfile.TemporaryDirectory() as folder:
            evidence = Path(folder) / "evidence.json"
            sidecar = Path(folder) / "witness.json"
            evidence.write_text(json.dumps({"records": [{}, {}]}), encoding="utf-8")
            sidecar.write_text('{"run_id":"PRIVATE", "run_id":"OTHER"}',
                               encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with patch.dict(sys.modules, {"trinity_acceptance": validated}), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                status = main([str(evidence), str(sidecar)])
            self.assertEqual(status, 2)
            self.assertEqual(output.getvalue(), "")
            self.assertIn("INVALID WITNESS PACKAGE", errors.getvalue())
            self.assertNotIn("PRIVATE", errors.getvalue())

    def test_cli_rejects_cross_run_labels_and_upstream_validation_error(self):
        validated = types.ModuleType("trinity_acceptance")
        validated.evaluate = lambda value: None
        with tempfile.TemporaryDirectory() as folder:
            evidence = Path(folder) / "evidence.json"
            sidecar = Path(folder) / "witness.json"
            evidence.write_text(json.dumps({"records": [{}, {}]}), encoding="utf-8")
            candidate = index()
            candidate["bindings"][1]["run_id"] = RUN_B
            sidecar.write_text(json.dumps(candidate), encoding="utf-8")
            with patch.dict(sys.modules, {"trinity_acceptance": validated}), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main([str(evidence), str(sidecar)]), 2)
            def reject(value):
                raise ValueError("untrusted original record data")
            validated.evaluate = reject
            sidecar.write_text(json.dumps(index()), encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with patch.dict(sys.modules, {"trinity_acceptance": validated}), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                self.assertEqual(main([str(evidence), str(sidecar)]), 2)
            self.assertNotIn("untrusted", errors.getvalue())
            self.assertEqual(output.getvalue(), "")

    def test_output_does_not_echo_untrusted_evidence(self):
        # The API exposes only fields explicitly allowed by the contract.
        obj = index()
        report = audit_correlation_index(2, obj)
        self.assertNotIn("credentials", json.dumps(report))
        self.assertNotIn("patient", json.dumps(report))

    def test_v1_cannot_claim_manifest_digest_verification(self):
        report = audit_correlation_index(2, index())
        self.assertFalse(report["manifest_digest_binding_verified"])
        self.assertFalse(report["provider_correlation_verified"])

    def test_v2_digest_binding_requires_computed_hash(self):
        digest = hashlib.sha256(b"synthetic manifest").hexdigest()
        obj = index()
        obj["schema_version"] = 2
        obj["manifest_sha256"] = digest
        report = audit_correlation_index(2, obj, manifest_sha256=digest)
        self.assertTrue(report["manifest_digest_binding_verified"])
        self.assertFalse(report["provider_correlation_verified"])
        self.assertIn("NO_GO", report["decision"])
        with self.assertRaises(WitnessCorrelationError):
            audit_correlation_index(2, obj, manifest_sha256="b" * 64)
        with self.assertRaises(WitnessCorrelationError):
            audit_correlation_index(2, obj)

    def test_v2_rejects_malformed_digest_and_v1_extra_field(self):
        digest = hashlib.sha256(b"test").hexdigest()
        for bad in ("invalid", 123, True, "f" * 65):
            with self.subTest(bad=bad):
                obj = index()
                obj["schema_version"] = 2
                obj["manifest_sha256"] = bad
                with self.assertRaises(WitnessCorrelationError):
                    audit_correlation_index(2, obj, manifest_sha256=digest)
        obj = index()
        obj["manifest_sha256"] = digest
        with self.assertRaises(WitnessCorrelationError):
            audit_correlation_index(2, obj, manifest_sha256=digest)

    def test_cli_v2_rejects_replaced_manifest_with_equal_record_count(self):
        validated = types.ModuleType("trinity_acceptance")
        validated.evaluate = lambda value: {"automatic_approval_performed": False}
        with tempfile.TemporaryDirectory() as folder:
            evidence = Path(folder) / "manifest.json"
            sidecar = Path(folder) / "sidecar.json"
            original = json.dumps({"records": [{"gate": 1}, {"gate": 2}]})
            substituted = json.dumps({"records": [{"gate": 9}, {"gate": 2}]})
            self.assertEqual(len(json.loads(original)["records"]),
                             len(json.loads(substituted)["records"]))
            evidence.write_text(original, encoding="utf-8")
            witness = index()
            witness["schema_version"] = 2
            witness["manifest_sha256"] = hashlib.sha256(original.encode()).hexdigest()
            sidecar.write_text(json.dumps(witness), encoding="utf-8")

            def execute():
                output, errors = io.StringIO(), io.StringIO()
                with patch.dict(sys.modules, {"trinity_acceptance": validated}), \
                        contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                    status = main([str(evidence), str(sidecar)])
                return status, output.getvalue(), errors.getvalue()

            status, output, errors = execute()
            self.assertEqual(status, 0)
            self.assertEqual(errors, "")
            self.assertTrue(json.loads(output)["manifest_digest_binding_verified"])
            evidence.write_text(substituted, encoding="utf-8")
            status, output, errors = execute()
            self.assertEqual(status, 2)
            self.assertEqual(output, "")
            self.assertIn("INVALID WITNESS PACKAGE", errors)
            self.assertNotIn("gate", errors)

    def test_cli_v2_requires_identical_bytes_even_with_same_json_values(self):
        validated = types.ModuleType("trinity_acceptance")
        validated.evaluate = lambda value: None
        with tempfile.TemporaryDirectory() as folder:
            evidence = Path(folder) / "manifest.json"
            sidecar = Path(folder) / "sidecar.json"
            manifest = json.dumps({"records": [{}, {}]})
            evidence.write_text(manifest, encoding="utf-8")
            witness = index()
            witness["schema_version"] = 2
            witness["manifest_sha256"] = hashlib.sha256(manifest.encode()).hexdigest()
            sidecar.write_text(json.dumps(witness), encoding="utf-8")
            evidence.write_text(manifest + "\n", encoding="utf-8")
            with patch.dict(sys.modules, {"trinity_acceptance": validated}), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main([str(evidence), str(sidecar)]), 2)


    def test_cli_require_v2_accepts_byte_bound_package_but_never_goes_live(self):
        validated = types.ModuleType("trinity_acceptance")
        validated.evaluate = lambda value: {"automatic_approval_performed": False}
        with tempfile.TemporaryDirectory() as folder:
            manifest = Path(folder) / "manifest.json"
            sidecar = Path(folder) / "sidecar.json"
            raw = json.dumps({"records": [{}, {}]}).encode("utf-8")
            manifest.write_bytes(raw)
            witness = index()
            witness["schema_version"] = 2
            witness["manifest_sha256"] = hashlib.sha256(raw).hexdigest()
            sidecar.write_text(json.dumps(witness), encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with patch.dict(sys.modules, {"trinity_acceptance": validated}), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                status = main(["--require-v2", str(manifest), str(sidecar)])
            self.assertEqual(status, 0)
            self.assertEqual(errors.getvalue(), "")
            result = json.loads(output.getvalue())
            self.assertTrue(result["manifest_digest_binding_verified"])
            self.assertFalse(result["provider_correlation_verified"])
            self.assertFalse(result["automatic_approval_performed"])
            self.assertIn("NO_GO", result["decision"])

    def test_cli_require_v2_rejects_legacy_even_if_labels_match(self):
        validated = types.ModuleType("trinity_acceptance")
        validated.evaluate = lambda value: None
        with tempfile.TemporaryDirectory() as folder:
            manifest = Path(folder) / "private_name_manifest.json"
            sidecar = Path(folder) / "private_name_sidecar.json"
            manifest.write_text(json.dumps({"records": [{}, {}]}), encoding="utf-8")
            sidecar.write_text(json.dumps(index()), encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with patch.dict(sys.modules, {"trinity_acceptance": validated}), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                status = main(["--require-v2", str(manifest), str(sidecar)])
            self.assertEqual(status, 2)
            self.assertEqual(output.getvalue(), "")
            self.assertIn("INVALID WITNESS PACKAGE", errors.getvalue())
            self.assertNotIn("private_name", errors.getvalue())

    def test_cli_require_v2_cannot_bypass_digest_mismatch(self):
        validated = types.ModuleType("trinity_acceptance")
        validated.evaluate = lambda value: None
        with tempfile.TemporaryDirectory() as folder:
            manifest = Path(folder) / "manifest.json"
            sidecar = Path(folder) / "sidecar.json"
            manifest.write_text(json.dumps({"records": [{}, {}]}), encoding="utf-8")
            witness = index()
            witness["schema_version"] = 2
            witness["manifest_sha256"] = "f" * 64
            sidecar.write_text(json.dumps(witness), encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with patch.dict(sys.modules, {"trinity_acceptance": validated}), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                status = main(["--require-v2", str(manifest), str(sidecar)])
            self.assertEqual(status, 2)
            self.assertEqual(output.getvalue(), "")
            self.assertIn("INVALID WITNESS PACKAGE", errors.getvalue())

if __name__ == "__main__":
    unittest.main()
