import os
import shutil
import subprocess
import unittest
from pathlib import Path

JAR = os.environ.get('TLA2TOOLS', '/tmp/claude-0/tlc/tla2tools.jar')


@unittest.skipUnless(shutil.which('java') and Path(JAR).is_file(), 'java e tla2tools.jar necessarios')
class TlaSpecs(unittest.TestCase):
    def test_all_specs_have_no_counterexample(self):
        root = Path(__file__).resolve().parents[1]
        r = subprocess.run([str(root / 'tools' / 'run_tla.sh')], env=dict(os.environ, TLA2TOOLS=JAR),
                           capture_output=True, text=True, timeout=900)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == '__main__':
    unittest.main()
