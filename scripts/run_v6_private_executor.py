"""NEXUS V6 private executor entrypoint: safe preflight, no V5 reuse.

This executor is intentionally read-only until the private runtime adapter is
implemented and reviewed. No token, DSN, event or patient data in output.
A JSON snapshot is diagnostic input, NOT trusted authorization for LIVE.
"""
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
try:
    from scripts.finite_test_admission_policy import RunAdmissionSnapshot, decide_new_run, Admission
except ModuleNotFoundError:
    from finite_test_admission_policy import RunAdmissionSnapshot, decide_new_run, Admission


def parse_utc(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timezone required")
    return dt.astimezone(timezone.utc)


def evaluate(snapshot, run_id):
    if not re.fullmatch(r"nia-pilot-[0-9]{8}-v6(?:-[a-z0-9]{4,20})?", run_id):
        raise ValueError("V6 run id required")
    if snapshot.get("run_id") != run_id:
        raise ValueError("Snapshot run mismatch")
    s = RunAdmissionSnapshot(
        now=parse_utc(snapshot["now"]),
        opens_at=parse_utc(snapshot["opens_at"]),
        closes_at=parse_utc(snapshot["closes_at"]),
        authority_until=parse_utc(snapshot["authority_until"]),
        fence_state=snapshot["fence_state"],
        relay_enabled=snapshot["relay_enabled"] is True,
        active_leases=snapshot["active_leases"],
        unresolved_operations=snapshot["unresolved_operations"],
        prior_run_same_binding_active=snapshot["prior_run_same_binding_active"] is True,
        unique_run_id=snapshot["unique_run_id"] is True,
        isolated_calendar_binding=snapshot["isolated_calendar_binding"] is True)
    if s.active_leases is not None and (type(s.active_leases) is not int or s.active_leases < 0):
        raise ValueError("Invalid lease count")
    if s.unresolved_operations is not None and (type(s.unresolved_operations) is not int or s.unresolved_operations < 0):
        raise ValueError("Invalid operation count")
    return decide_new_run(s)


def main(argv=None):
    parser = argparse.ArgumentParser(description="V6 TEST preflight; never START/WRITE")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--snapshot", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
        decision = evaluate(snapshot, args.run_id)
        status = "PREFLIGHT_ELIGIBLE_NOT_AUTHORIZED_TO_START" if decision is Admission.ALLOW else decision.value
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        status = "DENY_INVALID_OR_MISSING_EVIDENCE"
    print(json.dumps({"run_id": args.run_id, "status": status,
                      "started": False, "provider_called": False,
                      "database_written": False}, sort_keys=True))
    return 0 if status == "PREFLIGHT_ELIGIBLE_NOT_AUTHORIZED_TO_START" else 2


if __name__ == "__main__":
    raise SystemExit(main())
