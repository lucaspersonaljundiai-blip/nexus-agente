"""Run a trusted local remediation command between redacted Gitleaks scans.
No automatic suppression, history rewrite, or credential rotation.
The remediation command must be supplied by an authorized operator.
"""
import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

def scan(mode, root, report):
    report.unlink(missing_ok=True)
    args = ["gitleaks", mode, str(root), "--redact=100", "--no-banner",
            "--report-format=json", "--report-path", str(report),
            "--exit-code=10"]
    result = subprocess.run(args, cwd=root, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, check=False)
    if result.returncode not in (0, 10):
        raise RuntimeError("Scanner failed; no approval.")
    findings = json.loads(report.read_text()) if report.exists() else []
    if not isinstance(findings, list) or (result.returncode == 10 and not findings):
        raise RuntimeError("Invalid scanner evidence.")
    if result.returncode == 0 and findings:
        raise RuntimeError("Inconsistent scanner evidence.")
    return {(f.get("Fingerprint") or repr((f.get("RuleID"), f.get("File"), f.get("StartLine")))) for f in findings}

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--max-rounds", type=int, default=25)
    p.add_argument("--test", nargs="+", required=True,
                   help="Independent regression command; place before --repair.")
    p.add_argument("--repair", nargs=argparse.REMAINDER, required=True)
    a = p.parse_args()
    if not a.repair or not 1 <= a.max_rounds <= 100:
        p.error("Supply trusted repair command and 1–100 rounds.")
    root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.json"
        seen = set()
        for step in range(a.max_rounds + 1):
            current = scan("dir", root, report)
            history = scan("git", root, report.with_name("history.json"))
            print(f"Round {step}: {len(current)} current, {len(history)} history", flush=True)
            state = (frozenset(current), frozenset(history))
            if not current and not history:
                return 0 if subprocess.run(a.test, cwd=root, check=False,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0 else 2
            if state in seen:
                print("Repeated scanner state; operator review required.")
                return 2
            seen.add(state)
            if step == a.max_rounds:
                break
            env = dict(os.environ, GITLEAKS_REDACTED_REPORT=str(report),
                       GITLEAKS_REDACTED_HISTORY_REPORT=str(report.with_name("history.json")))
            result = subprocess.run(a.repair, cwd=root, env=env, check=False,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if result.returncode:
                print("Repair command failed; operator review required.")
                return 2
            if subprocess.run(a.test, cwd=root, check=False, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode:
                print("Regression test failed; no approval.")
                return 2
        print("Round limit reached; unresolved.")
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
