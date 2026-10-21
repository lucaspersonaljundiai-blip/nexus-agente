"""Run historical and current suites without silently missing teste_*.py."""
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
commands = [
    [sys.executable, '-m', 'unittest', 'discover', '-s', '.', '-p', 'teste*.py', '-q'],
    [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test*.py', '-q'],
]
for command in commands:
    result = subprocess.run(command, cwd=root)
    if result.returncode:
        raise SystemExit(result.returncode)
