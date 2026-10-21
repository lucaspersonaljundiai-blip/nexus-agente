"""Portable standard-library sharded regression runner for GitHub and offline dev.

All test*.py modules and historical teste*.py files are run. No Meta/Google
secrets, network actions, or fixture data from real patients are required.
"""
from __future__ import annotations
import concurrent.futures
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests'
SHARDS = 5
MODULES = sorted(p.stem for p in TESTS.glob('test*.py') if p.stem != '__init__')
COMMANDS = {f'current_{i}': [sys.executable, '-m', 'unittest', '-q',
             *(f'tests.{m}' for index, m in enumerate(MODULES) if index % SHARDS == i)]
            for i in range(SHARDS)}
COMMANDS['historical'] = [sys.executable, '-m', 'unittest', 'discover', '-s', '.', '-p', 'teste*.py', '-q']


def execute(name: str, command: list[str], log_dir: Path) -> dict:
    env = os.environ.copy()
    # Old fixtures use top-level imports such as `from test_cascade import ...`.
    env['PYTHONPATH'] = os.pathsep.join((str(TESTS), str(ROOT), env.get('PYTHONPATH', '')))
    started = time.monotonic()
    try:
        proc = subprocess.run(command, cwd=ROOT, env=env, capture_output=True,
                              text=True, timeout=240, check=False)
        output = proc.stdout + '\n' + proc.stderr
        exit_code = proc.returncode
    except subprocess.TimeoutExpired as exc:
        output = str(exc)
        exit_code = 124
    (log_dir / f'{name}.log').write_text(output, encoding='utf-8')
    m = re.search(r'Ran\s+(\d+)\s+tests?', output)
    ok = exit_code == 0 and m is not None and '\nOK' in output
    return {'group': name, 'tests': int(m.group(1)) if m else None,
            'passed': bool(ok), 'duration_seconds': round(time.monotonic() - started, 1),
            'log': str(log_dir / f'{name}.log'), 'failure_tail': output[-9000:] if not ok else None}


def main() -> int:
    destination = os.environ.get('NEXUS_TEST_LOG_DIR')
    log_dir = Path(destination) if destination else Path(tempfile.mkdtemp(prefix='nexus-test-shards-'))
    log_dir.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(execute, name, cmd, log_dir) for name, cmd in COMMANDS.items()]
        results = [future.result() for future in futures]
    total = sum((r['tests'] or 0) for r in results)
    passed = all(r['passed'] for r in results)
    print(json.dumps({'passed': passed, 'total_tests': total,
                      'test_modules': len(MODULES), 'groups': results}, indent=2, ensure_ascii=False))
    # Print failing fixture logs in CI, which cannot read the runner's /tmp files.
    # All these tests use fictitious offline fixtures only; no credentials.
    for result in results:
        if not result['passed']:
            print(f"\n--- FAILING SHARD {result['group']} ---\n{result['failure_tail']}", file=sys.stderr)
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
