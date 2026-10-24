"""Read-only, fail-closed compatibility probes for the exact PR #75/#93 sources.

Usage: python test_trinity_contract_drift.py PATH_TO_PR75_MODULE PATH_TO_PR93_MODULE
The two arguments MUST point at source bytes fetched from the specified PR
heads; this file never fetches GitHub itself and never contacts any provider.

These probes illustrate contract differences and gaps. They are NOT another
production validator, not proof of source authenticity, and not an E2E verdict.
"""
from __future__ import annotations

import hashlib
import importlib.util
import sys
import unittest
from pathlib import Path

# Git blob IDs from 24 Oct 2026; fail if reviewed source differs.
PR75_BLOB = "93708b536882841fcc4b1076449cbc3520a31ef7"
PR93_BLOB = "c2da0f5e8191eb168a3d3423d9e301b2913b99fa"
SHA = "a" * 40
RUN = "run_abcdefghijklmnop"
MOD75 = None
MOD93 = None


def _verified_module(path: str, expected: str, name: str):
    source = Path(path).read_bytes()
    git_blob = hashlib.sha1(b"blob " + str(len(source)).encode("ascii") + b"\0" + source).hexdigest()
    if git_blob != expected:
        raise RuntimeError(f"source drift: {name} Git blob mismatch; not testing reviewed bytes")
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load verified {name} source")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rows(run=RUN):
    return [dict(run_id=run, gate=f"G{i:02d}", status="NÃO EXECUTADO",
                 deployed_sha="", evidence_ref="", evidence_digest="", producer="",
                 reviewer="", review_ref="") for i in range(1, 11)]


def mark_declared(row, sha=SHA):
    row.update(status="PASSOU", deployed_sha=sha, evidence_ref="claim-only",
               evidence_digest="digest-not-authenticated", producer="producer",
               reviewer="reviewer", review_ref="review-not-authenticated")


def witness(count=0, run=RUN, sha=SHA, version=2, scenario="initial_01"):
    index = {"schema_version": version, "run_id": run, "deployed_sha": sha,
             "bindings": [{"record_index": i, "run_id": run,
                           "deployed_sha": sha, "scenario_id": scenario}
                          for i in range(count)]}
    if version == 2:
        index["manifest_sha256"] = hashlib.sha256(b"test-manifest").hexdigest()
    return index


class ContractDriftProbes(unittest.TestCase):
    def test_01_short_run_id_passes_93_but_is_rejected_by_75(self):
        self.assertEqual(MOD93.validate_evidence_form(rows("run1"), "run1"), ())
        with self.assertRaises(MOD75.WitnessCorrelationError):
            MOD75.audit_correlation_index(0, witness(run="run1"),
                                          manifest_sha256=hashlib.sha256(b"test-manifest").hexdigest())

    def test_02_nonhex_sha_passes_93_but_is_rejected_by_75(self):
        x = rows()
        mark_declared(x[0], sha="versao-a")
        self.assertEqual(MOD93.validate_evidence_form(x, RUN), ("G01",))
        with self.assertRaises(MOD75.WitnessCorrelationError):
            MOD75.audit_correlation_index(0, witness(sha="versao-a"),
                                          manifest_sha256=hashlib.sha256(b"test-manifest").hexdigest())

    def test_03_thirteen_field_rows_rejected_while_nine_field_projection_accepted(self):
        x = rows()
        enriched = [dict(row, scenario_id="initial_01", environment="offline_mock",
                         observed_at_utc="2026-10-24T18:00:00Z", limitations="synthetic")
                    for row in x]
        with self.assertRaisesRegex(ValueError, "invalid record fields"):
            MOD93.validate_evidence_form(enriched, RUN)
        only_nine_fields = [{key: row[key] for key in MOD93.REQUIRED} for row in enriched]
        self.assertEqual(MOD93.validate_evidence_form(only_nine_fields, RUN), ())
        # Projection does NOT verify excluded fields. An E2E decision must never
        # be inferred from this successful structural validation.

    def test_04_v2_manifest_digest_mismatch_fails_closed(self):
        obj = witness()
        correct = hashlib.sha256(b"test-manifest").hexdigest()
        self.assertTrue(MOD75.audit_correlation_index(0, obj,
                                                       manifest_sha256=correct)["manifest_digest_binding_verified"])
        with self.assertRaises(MOD75.WitnessCorrelationError):
            MOD75.audit_correlation_index(0, obj,
                                          manifest_sha256=hashlib.sha256(b"test-manifest\n").hexdigest())

    def test_05_v1_legacy_can_parse_but_has_no_digest_binding_and_no_go(self):
        report = MOD75.audit_correlation_index(0, witness(version=1))
        self.assertFalse(report["manifest_digest_binding_verified"])
        self.assertFalse(report["provider_correlation_verified"])
        self.assertFalse(report["automatic_approval_performed"])
        self.assertIn("NO_GO", report["decision"])
        # CLI --require-v2 must be used for mandatory V2; this lower-level
        # audit function deliberately remains V1-compatible.

    def test_06_permuted_scenario_bindings_are_not_authenticated(self):
        obj = witness(count=2)
        obj["bindings"][1]["scenario_id"] = "reschedule_01"
        digest = hashlib.sha256(b"test-manifest").hexdigest()
        original = MOD75.audit_correlation_index(2, obj, manifest_sha256=digest)
        obj["bindings"][0]["scenario_id"], obj["bindings"][1]["scenario_id"] = (
            obj["bindings"][1]["scenario_id"], obj["bindings"][0]["scenario_id"])
        swapped = MOD75.audit_correlation_index(2, obj, manifest_sha256=digest)
        self.assertTrue(original["metadata_labels_consistent"])
        self.assertTrue(swapped["metadata_labels_consistent"])
        self.assertEqual(original["declared_scenario_count"], swapped["declared_scenario_count"])
        self.assertFalse(swapped["provider_correlation_verified"])
        self.assertIn("NO_GO", swapped["decision"])
        # Known limitation: sidecar label validation cannot authenticate each
        # record's actual scenario provenance. Requires independent reconciliation.

    def test_07_ten_declared_pass_labels_still_do_not_grant_e2e(self):
        x = rows()
        for row in x:
            mark_declared(row)
        self.assertEqual(len(MOD93.validate_evidence_form(x, RUN)), 10)
        digest = hashlib.sha256(b"test-manifest").hexdigest()
        report = MOD75.audit_correlation_index(0, witness(), manifest_sha256=digest)
        self.assertFalse(report["provider_correlation_verified"])
        self.assertFalse(report["automatic_approval_performed"])
        self.assertIn("NO_GO", report["decision"])

    def test_08_multi_evidence_record_count_is_not_ten_gate_rows(self):
        digest = hashlib.sha256(b"test-manifest").hexdigest()
        report = MOD75.audit_correlation_index(2, witness(count=2), manifest_sha256=digest)
        self.assertEqual(report["bound_record_count"], 2)
        self.assertEqual(len(rows()), 10)
        with self.assertRaisesRegex(ValueError, "ten gate"):
            MOD93.validate_evidence_form(rows()[:2], RUN)
        self.assertIn("NO_GO", report["decision"])


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: python test_trinity_contract_drift.py PATH_PR75_MODULE PATH_PR93_MODULE")
    MOD75 = _verified_module(sys.argv[1], PR75_BLOB, "nexus_pr75_source")
    MOD93 = _verified_module(sys.argv[2], PR93_BLOB, "nexus_pr93_source")
    unittest.main(argv=[sys.argv[0]], verbosity=2)
