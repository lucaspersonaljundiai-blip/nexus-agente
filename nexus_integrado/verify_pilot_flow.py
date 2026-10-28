"""Run the named offline regression suite and save reproducible evidence.

This subset covers changed scheduling components; it is not the repository's
entire suite, PostgreSQL validation, or WhatsApp/Google E2E certification.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sys
import unittest

from pilot_flow_scenario import FIXTURE, run

SUITE = (
    'test_access.py', 'test_advance_bridge.py', 'test_booking_bridge.py',
    'test_cancel_bridge.py', 'test_cascade.py', 'test_cascade_api.py',
    'test_cascade_outbox.py', 'test_cascade_outbox_api.py', 'test_cascade_stress.py',
    'test_conversations.py', 'test_dashboard.py', 'test_durable_agenda.py', 'test_google_flow.py',
    'test_integrity.py', 'test_operational_safety.py', 'test_outbox_recovery_demo.py',
    'test_outbox_retry_policy.py', 'test_pilot_cascade_limits.py', 'test_pilot_flow_policy.py', 'test_rules.py',
    'test_scheduling_api.py', 'test_uncertain_delivery_recovery.py', 'test_workflow.py',
    'test_patient_postponement.py',
    'test_pilot_persistent_depth.py',
    'test_pilot_patient_request_gate.py', 'test_pilot_contact_policy_outbox.py',
    'test_pilot_contact_policy_sqlite.py', 'test_pilot_single_slot_cascade.py',
    'test_pilot_slot_policy_sqlite.py', 'test_pilot_fixture_contract.py',
    'test_contact_budget_concurrency_review.py',
    'test_pilot_offer_expiry.py',
)
BASE_COMMIT = '7b14d266105c07a5d16e96629c30890a55552ada'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report-dir', required=True, type=Path)
    parser.add_argument('--suite', nargs='+', choices=SUITE,
                        help='Run only named modules affected by this change')
    args = parser.parse_args()
    selected = tuple(dict.fromkeys(args.suite or SUITE))
    root = Path(__file__).resolve().parent
    tests = unittest.TestSuite()
    for name in selected:
        if not (root / 'tests' / name).is_file():
            raise FileNotFoundError(name)
        tests.addTests(unittest.TestLoader().discover(str(root / 'tests'), pattern=name))
    log = io.StringIO()
    result = unittest.TextTestRunner(stream=log, verbosity=2).run(tests)
    report = {
        'executed_at_utc': datetime.now(timezone.utc).isoformat(),
        'base_commit': BASE_COMMIT, 'suite': list(selected),
        'tests_run': result.testsRun, 'failures': len(result.failures),
        'errors': len(result.errors), 'skipped': len(result.skipped),
        'successful': result.wasSuccessful(), 'production_ready': False,
        'scope': 'offline SQLite and loopback HTTP; no external provider calls',
    }
    files = {root / 'verify_pilot_flow.py', FIXTURE}
    for module in tuple(sys.modules.values()):
        location = getattr(module, '__file__', None)
        if location:
            path = Path(location).resolve()
            if path.is_relative_to(root) and path.suffix == '.py':
                files.add(path)
    report['source_sha256'] = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in sorted(files)}
    args.report_dir.mkdir(parents=True, exist_ok=True)
    (args.report_dir / 'verification.log').write_text(log.getvalue(), encoding='utf-8')
    if result.wasSuccessful():
        scenario = run()
        (args.report_dir / 'scenario.json').write_text(
            json.dumps(scenario, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        report['scenario_status'] = scenario['status']
    else:
        report['scenario_status'] = 'not_run_due_to_regression_failure'
    (args.report_dir / 'verification.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in ('source_sha256', 'suite')},
                     ensure_ascii=False, indent=2))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
