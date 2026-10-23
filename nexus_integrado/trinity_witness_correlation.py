"""Trinity-only offline check of *declared* E2E witness provenance.

Complements, but does not replace, trinity_acceptance's claim classification.
A matching run_id / deployed_sha is self-reported metadata, NOT evidence that
providers ran, the links exist, or any #47 acceptance gate has passed.
No network, credentials, message dispatch, patient data, or runtime integration.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SHA40 = re.compile(r"[a-fA-F0-9]{40}\Z")
RUN_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{15,63}\Z")
SCENARIO_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{1,31}\Z")
MAX_CLAIMS = 100
MAX_BYTES = 1_000_000


class WitnessCorrelationError(ValueError):
    """A witness index is internally inconsistent; its contents are untrusted."""


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    output: dict[str, object] = {}
    for key, value in pairs:
        if key in output:
            raise WitnessCorrelationError("duplicate JSON key")
        output[key] = value
    return output


def audit_correlation_index(record_count: int, index: object) -> dict:
    """Check a sidecar's 1:1 bindings to an already separately audited manifest.

    The caller MUST first validate the evidence manifest using
    trinity_acceptance.evaluate, and pass len(manifest['records']) as
    record_count. This sidecar cannot prove that records describe the same
    real operation: it only rejects inconsistent *labels* and missing joins.

    Expected sidecar: {schema_version, run_id, deployed_sha, bindings}.
    Every binding: {record_index, run_id, deployed_sha, scenario_id}.
    No patient, provider, environment, credentials, or free-text fields.
    """
    if type(record_count) is not int or not 0 <= record_count <= MAX_CLAIMS:
        raise WitnessCorrelationError("record count is invalid")
    if type(index) is not dict or set(index) != {
            "schema_version", "run_id", "deployed_sha", "bindings"}:
        raise WitnessCorrelationError("index fields are invalid")
    if type(index["schema_version"]) is not int or index["schema_version"] != 1:
        raise WitnessCorrelationError("index schema is unsupported")
    run_id = index["run_id"]
    deployed_sha = index["deployed_sha"]
    if type(run_id) is not str or not RUN_ID.fullmatch(run_id):
        raise WitnessCorrelationError("run_id is invalid")
    if type(deployed_sha) is not str or not SHA40.fullmatch(deployed_sha):
        raise WitnessCorrelationError("deployed_sha is invalid")
    bindings = index["bindings"]
    if type(bindings) is not list or len(bindings) != record_count:
        raise WitnessCorrelationError("bindings do not match record count")

    seen: set[int] = set()
    gate_scenarios: set[str] = set()
    for item in bindings:
        if type(item) is not dict or set(item) != {
                "record_index", "run_id", "deployed_sha", "scenario_id"}:
            raise WitnessCorrelationError("binding fields are invalid")
        position = item["record_index"]
        if type(position) is not int or position < 0 or position >= record_count:
            raise WitnessCorrelationError("record_index is out of bounds")
        if position in seen:
            raise WitnessCorrelationError("duplicate record_index")
        seen.add(position)
        if item["run_id"] != run_id:
            raise WitnessCorrelationError("cross-run witness labels")
        sha = item["deployed_sha"]
        if type(sha) is not str or not SHA40.fullmatch(sha) or sha.lower() != deployed_sha.lower():
            raise WitnessCorrelationError("cross-deployment witness labels")
        scenario_id = item["scenario_id"]
        if type(scenario_id) is not str or not SCENARIO_ID.fullmatch(scenario_id):
            raise WitnessCorrelationError("scenario_id is invalid")
        gate_scenarios.add(scenario_id)

    # This is intentionally NOT an E2E result. Even ten positive provider
    # claims with matching labels still require inspection of real logs and
    # independent, human-led reconciliation before a gate can be accepted.
    return {
        "schema_version": 1,
        "declared_run_id": run_id,
        "declared_deployed_sha": deployed_sha.lower(),
        "bound_record_count": record_count,
        "declared_scenario_count": len(gate_scenarios),
        "metadata_labels_consistent": True,
        "provider_correlation_verified": False,
        "automatic_approval_performed": False,
        "decision": "NO_GO_PENDING_INDEPENDENT_E2E_REVIEW",
        "notice": ("Labels and record indexes only; source evidence, deployment, "
                   "providers and run provenance were not checked."),
    }


def _read_bounded_json(path: Path) -> object:
    if path.stat().st_size > MAX_BYTES:
        raise WitnessCorrelationError("document exceeds size limit")
    return json.loads(path.read_text(encoding="utf-8"),
                      object_pairs_hook=_reject_duplicate_keys)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Checagem Trinity de rótulos de correlação, sem aprovação E2E")
    parser.add_argument("evidence_manifest", type=Path)
    parser.add_argument("witness_index", type=Path)
    args = parser.parse_args(argv)
    try:
        evidence = _read_bounded_json(args.evidence_manifest)
        # Reuse PR #62's established contract instead of duplicating URL,
        # metadata, status, and SHA validation in this separate front.
        from trinity_acceptance import evaluate
        evaluate(evidence)
        index = _read_bounded_json(args.witness_index)
        report = audit_correlation_index(len(evidence["records"]), index)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, RecursionError, TypeError):
        # Never echo paths, invalid field values or source JSON to stderr.
        print("INVALID WITNESS PACKAGE", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
