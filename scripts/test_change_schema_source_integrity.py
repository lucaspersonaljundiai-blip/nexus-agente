"""Verify actual historical pins and fail-closed behavior."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from change_schema_source_integrity import PINS, verify_manifest, verify_reviewed_bytes
from build_change_schema_delta import build

ROOT = Path(__file__).resolve().parents[1]


class SourceIntegrityTest(unittest.TestCase):
    def test_reviewed_source_and_tampering(self):
        manifest = json.loads((ROOT / 'docs/evidence/change-migration-source-manifest-20261114.json').read_text())
        with tempfile.TemporaryDirectory() as temp:
            fixture = Path(temp)
            for path, (blob, _) in PINS.items():
                raw = subprocess.check_output(['git', 'cat-file', 'blob', blob], cwd=ROOT)
                target = fixture / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
                self.assertEqual(raw, verify_reviewed_bytes(raw, blob))
                with self.assertRaises(ValueError):
                    verify_reviewed_bytes(raw + b'!', blob)
            verify_manifest(fixture, manifest)
            self.assertTrue(build(fixture).rstrip().endswith('ROLLBACK;'))
            with self.assertRaises(ValueError):
                verify_manifest(fixture, {**manifest, 'files': manifest['files'][:-1]})
            with self.assertRaises(ValueError):
                verify_manifest(fixture, {**manifest, 'source_commit': '0' * 40})
            first = manifest['files'][0]['path']
            (fixture / first).write_bytes(b'changed')
            with self.assertRaises(ValueError):
                verify_manifest(fixture, manifest)


if __name__ == '__main__':
    unittest.main()
