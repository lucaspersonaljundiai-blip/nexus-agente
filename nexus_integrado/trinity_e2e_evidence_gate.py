"""Offline evidence-form validator for Trinity's E2E acceptance matrix.

Checks completeness and correlation, NOT truth, authenticity, or provider results.
Never promotes a gate to PASSOU without independent verification.
"""
GATES = tuple(f"G{i:02d}" for i in range(1, 11))
REQUIRED = ("run_id", "gate", "status", "deployed_sha", "evidence_ref",
            "evidence_digest", "producer", "reviewer", "review_ref")

def validate_evidence_form(records, expected_run_id):
    if type(expected_run_id) is not str or not expected_run_id.strip():
        raise ValueError("missing target run_id")
    if type(records) not in (list, tuple) or len(records) != 10:
        raise ValueError("expected exactly ten gate records")
    seen = set()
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
            if record["producer"] == record["reviewer"]:
                raise ValueError("no independent review")
    return tuple(record["gate"] for record in records if record["status"] == "PASSOU")
