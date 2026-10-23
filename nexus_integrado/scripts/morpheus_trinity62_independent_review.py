"""Independent offline review of Trinity's evidence inventory at 08a1bf4.

Run from nexus_integrado:
  PYTHONPATH=. python scripts/morpheus_trinity62_independent_review.py -v
No network or provider calls. All input is synthetic.
"""
import copy
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from trinity_acceptance import EvidenceContractError, evaluate

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/lucaspersonaljundiai-blip/nexus-agente"
STATES = tuple(itertools.product(("offline_mock", "provider_sandbox"),
                                ("passed", "failed", "not_run")))


def item(gate, state, index):
    environment, result = state
    sha = f"{index + 1:040x}"
    value = dict(gate=gate, environment=environment, result=result, commit=sha)
    if result != "not_run":
        value["evidence_url"] = f"{REPO}/commit/{sha}"
    return value


def manifest(records):
    return dict(schema_version=1, base_commit="a" * 40, records=records)


def run_cli(raw):
    with tempfile.TemporaryDirectory(prefix="synthetic-review-") as directory:
        path = Path(directory) / "manifest.json"
        path.write_bytes(raw)
        return subprocess.run(
            [sys.executable, "-I", str(ROOT / "trinity_acceptance.py"), str(path)],
            env={"PATH": os.defpath, "LANG": "C.UTF-8"},
            capture_output=True, text=True, timeout=10, check=False)


class IndependentReview(unittest.TestCase):
    def test_all_state_triples_at_every_gate_preserve_failure_and_no_approval(self):
        # 6^3 combinations at each of 10 gates = 2160 independent manifests.
        for gate in range(1, 11):
            for states in itertools.product(STATES, repeat=3):
                with self.subTest(gate=gate, states=states):
                    records = [item(gate, state, i) for i, state in enumerate(states)]
                    report = evaluate(manifest(records))
                    failures = any(result == "failed" for _, result in states)
                    successes = [env for env, result in states if result == "passed"]
                    expected = ("failure_reported" if failures else
                                "provider_claim_needs_independent_review" if "provider_sandbox" in successes else
                                "local_only" if successes else "not_executed")
                    self.assertEqual(report["gates"][gate - 1]["documentary_status"], expected)
                    self.assertFalse(report["automatic_approval_performed"])
                    self.assertTrue(report["human_review_and_external_correlation_required"])
                    self.assertEqual(sum(g["evidence_records"] for g in report["gates"]), 3)
                    self.assertEqual(report["documentary_counts"].get("no_evidence"), 9)

    def test_capacity_exactly_100_and_101_distinct_records(self):
        records = [item(i % 10 + 1, ("provider_sandbox", "passed"), i) for i in range(101)]
        report = evaluate(manifest(records[:100]))
        self.assertEqual([g["evidence_records"] for g in report["gates"]], [10] * 10)
        self.assertFalse(report["automatic_approval_performed"])
        with self.assertRaises(EvidenceContractError):
            evaluate(manifest(records))

    def test_cli_size_limit_counts_utf8_bytes_not_characters(self):
        raw = json.dumps(manifest([]), ensure_ascii=False) + " " * 1_000_001
        result = run_cli(raw.encode())
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "INVALID EVIDENCE MANIFEST: manifest exceeds size limit\n")
        # Characters < 1 MB, bytes > 1 MB; size guard must precede field checks.
        text = json.dumps({"synthetic_sensitive_marker": "é" * 510_000}, ensure_ascii=False)
        self.assertLess(len(text), 1_000_000)
        self.assertGreater(len(text.encode()), 1_000_000)
        result = run_cli(text.encode())
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "INVALID EVIDENCE MANIFEST: manifest exceeds size limit\n")

    def test_evaluation_does_not_mutate_input_or_share_report_state(self):
        source = manifest([item(1, ("provider_sandbox", "failed"), 0),
                           item(1, ("provider_sandbox", "passed"), 1)])
        before = copy.deepcopy(source)
        first = evaluate(source)
        first["gates"].clear()
        first["automatic_approval_performed"] = True
        self.assertEqual(source, before)
        second = evaluate(source)
        self.assertEqual(len(second["gates"]), 10)
        self.assertEqual(second["gates"][0]["documentary_status"], "failure_reported")
        self.assertFalse(second["automatic_approval_performed"])

    def test_cli_all_ten_provider_claims_are_still_unapproved(self):
        source = manifest([item(g, ("provider_sandbox", "passed"), g) for g in range(1, 11)])
        result = run_cli(json.dumps(source).encode())
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        self.assertFalse(report["automatic_approval_performed"])
        self.assertTrue(report["human_review_and_external_correlation_required"])
        self.assertEqual(report["documentary_counts"], {"provider_claim_needs_independent_review": 10})

    def test_cli_non_json_and_invalid_types_do_not_echo_input(self):
        marker = "synthetic_sensitive_marker"
        cases = [b"\xff", marker.encode(), b"[]", b"null", b"true", b"42",
                 json.dumps({marker: marker}).encode(),
                 json.dumps(manifest([{marker: marker}])).encode()]
        for raw in cases:
            with self.subTest(raw_type=raw[:1]):
                result = run_cli(raw)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertNotIn(marker, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertNotIn("synthetic-review-", result.stderr)


if __name__ == "__main__":
    unittest.main()
