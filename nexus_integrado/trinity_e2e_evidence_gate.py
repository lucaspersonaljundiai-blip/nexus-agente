"""Validate the *structure* of Trinity's declared E2E evidence matrix.

The returned gate labels are self-reported PASSOU claims with structurally complete
metadata; they are not proof of provider activity, authentic review, or E2E approval.
"""

GATES = tuple(f"G{i:02d}" for i in range(1, 11))
REQUIRED = ("run_id", "gate", "status", "deployed_sha", "evidence_ref",
            "evidence_digest", "producer", "reviewer", "review_ref")


def validate_evidence_form(records, expected_run_id):
    """Return structurally consistent declared-PASSOU gates, never an E2E verdict."""
    if (type(expected_run_id) is not str or not expected_run_id.strip()
            or expected_run_id != expected_run_id.strip()):
        raise ValueError("missing or noncanonical target run_id")
    if type(records) not in (list, tuple) or len(records) != 10:
        raise ValueError("expected exactly ten gate records")
    seen = set()
    declared_run_sha = None
    for record in records:
        if type(record) is not dict or set(record) != set(REQUIRED):
            raise ValueError("invalid record fields")
        gate = record["gate"]
        if type(gate) is not str or gate not in GATES or gate in seen:
            raise ValueError("duplicate or unknown gate")
        seen.add(gate)
        if record["run_id"] != expected_run_id:
            raise ValueError("mixed run_id")
        status = record["status"]
        if status not in ("PASSOU", "FALHOU", "NÃO EXECUTADO"):
            raise ValueError("invalid status")
        if status == "PASSOU":
            for field in REQUIRED[3:]:
                value = record[field]
                if type(value) is not str or not value.strip():
                    raise ValueError(f"PASSOU missing {field}")
            # Remove trivial whitespace/case identity evasions, without claiming
            # that strings prove who reviewed the underlying evidence.
            for field in ("deployed_sha", "producer", "reviewer"):
                if record[field] != record[field].strip():
                    raise ValueError(f"noncanonical {field}")
            if record["producer"].casefold() == record["reviewer"].casefold():
                raise ValueError("no independent review")
        # Compare EVERY supplied deploy label, including failed and unexecuted
        # gates. A mixed-version run must not be accepted merely because a gate
        # is not PASSOU. Missing labels remain permitted on non-PASSOU gates.
        # Consistent labels do NOT authenticate the deployed version.
        label = record["deployed_sha"]
        if label not in ("", None):
            if type(label) is not str or not label.strip() or label != label.strip():
                raise ValueError("noncanonical deployed_sha")
            sha = label.casefold()
            if declared_run_sha is not None and sha != declared_run_sha:
                raise ValueError("mixed deployed_sha")
            declared_run_sha = sha
    return tuple(record["gate"] for record in records if record["status"] == "PASSOU")
