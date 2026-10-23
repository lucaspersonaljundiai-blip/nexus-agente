"""Reuse the unchanged owned-VM runner with only the additional tenant suite.

No DSN option and no change to the runner's environment, identity, lifecycle,
source pins or network guards. The patched object is its test-suite factory,
never an application implementation.
"""
import json
from pathlib import Path
import sys
from unittest.mock import patch

import run_morpheus_published_booking_vm as runner


def main():
    project = Path(__file__).resolve().parents[1]
    pins = json.loads((project / 'tools/morpheus_multiclinic_sources.json').read_text())
    for name, expected in pins.items():
        if runner.git_blob((project / name).read_bytes()) != expected:
            raise RuntimeError('Pinned additional source mismatch: ' + name)
    sys.path[:0] = [str(project / 'nexus_integrado'), str(project / 'nexus_integrado/tests')]
    from scripts import morpheus_published_booking_pg_suite as original
    from scripts.morpheus_multiclinic_pg_suite import multiclinic_suite, CASE_COUNT
    with patch.object(original, 'composition_suite', multiclinic_suite), \
            patch.object(original, 'CASE_COUNT', CASE_COUNT):
        return runner.main()


if __name__ == '__main__':
    raise SystemExit(main())
