"""Offline regression tests for PR123 source-provenance isolation.

Synthetic modules only. No external connections or real NEXUS operations.
Run: python -m unittest discover -s tools/trinity_lab -p 'test_verify_pr123_provenance.py' -v
"""
import contextlib
import hashlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import verify_pr122_pr101 as verifier
from verify_pr122_pr101 import (
    preflight, load_pinned_sources,
    _IMPORT_ORDER as ORDER, _PACKAGE_NAMES as PACKAGES,
)

MODULES = {
    "nexus_integrado/trinity_ux_tap_audit.py": "TAPS=2\n",
    "nexus_integrado/nexus_adaptacao/channel_presentation.py": "CHOICES=2\n",
    "nexus_integrado/nexus_adaptacao/family_pilot_buttons.py":
        "from .channel_presentation import CHOICES\n"
        "def build_slot_menu(*args): return CHOICES\n"
        "def build_slot_confirmation(*args): return CHOICES\n"
        "def validate_slot_payload(*args): return None\n",
    "nexus_integrado/trinity_ux_sender_witness.py":
        "from nexus_integrado.trinity_ux_tap_audit import TAPS\n"
        "def witness_sender_then_ux(*args): return TAPS\n",
}


def git_blob(data: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\x00" + data).hexdigest()


class ProvenanceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        for relative, code in MODULES.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(code)
        self.expected = {path: git_blob(code.encode()) for path, code in MODULES.items()}

    def tearDown(self):
        for name in (*PACKAGES, *(name for name, _ in ORDER)):
            sys.modules.pop(name, None)
        self.temp.cleanup()

    def read_verified(self):
        with patch.dict(verifier.PINNED_FILES, self.expected, clear=True):
            with contextlib.redirect_stdout(io.StringIO()):
                return preflight(self.root)

    def load(self):
        return load_pinned_sources(self.root, self.read_verified())

    def test_unpinned_package_initializer_never_executes(self):
        marker = self.root / "SENTINEL"
        init = self.root / "nexus_integrado/nexus_adaptacao/__init__.py"
        init.write_text(
            f'from pathlib import Path\nPath({str(marker)!r}).write_text("unsafe")\n'
        )
        functions = self.load()
        self.assertEqual(functions[0](), 2)
        self.assertEqual(functions[1](), 2)
        self.assertFalse(marker.exists())

    def test_file_swap_after_preflight_does_not_change_executed_bytes(self):
        snapshot = self.read_verified()
        marker = self.root / "SENTINEL"
        target = self.root / "nexus_integrado/trinity_ux_sender_witness.py"
        target.write_text(
            f'from pathlib import Path\nPath({str(marker)!r}).write_text("unsafe")\n'
        )
        functions = load_pinned_sources(self.root, snapshot)
        self.assertEqual(functions[0](), 2)
        self.assertFalse(marker.exists())

    def test_modified_pinned_file_blocks(self):
        (self.root / "nexus_integrado/trinity_ux_tap_audit.py").write_text("TAPS=333\n")
        with self.assertRaisesRegex(SystemExit, "BLOCKED blob mismatch"):
            self.read_verified()

    def test_missing_pinned_file_blocks(self):
        (self.root / "nexus_integrado/trinity_ux_tap_audit.py").unlink()
        with self.assertRaisesRegex(SystemExit, "BLOCKED missing original source"):
            self.read_verified()

    def test_preloaded_package_blocks(self):
        sys.modules["nexus_integrado"] = object()
        with self.assertRaisesRegex(SystemExit, "BLOCKED preloaded module"):
            self.load()

    def test_unpinned_transitive_module_cannot_import(self):
        rel = "nexus_integrado/trinity_ux_sender_witness.py"
        source = "import nexus_integrado.nexus_adaptacao.rules\n"
        (self.root / rel).write_text(source)
        self.expected[rel] = git_blob(source.encode())
        with self.assertRaises(ModuleNotFoundError):
            self.load()

    def test_unpinned_rules_stays_unloaded(self):
        (self.root / "nexus_integrado/nexus_adaptacao/rules.py").write_text("X=1\n")
        functions = self.load()
        self.assertEqual(functions[2](), 2)
        self.assertNotIn("nexus_integrado.nexus_adaptacao.rules", sys.modules)

    def test_legacy_import_traverses_unpinned_initializer(self):
        marker = self.root / "SENTINEL"
        init = self.root / "nexus_integrado/nexus_adaptacao/__init__.py"
        init.write_text(
            f'from pathlib import Path\nPath({str(marker)!r}).write_text("legacy")\n'
        )
        code = (f"import sys;sys.path.insert(0,{str(self.root)!r});"
                "from nexus_integrado.nexus_adaptacao.family_pilot_buttons "
                "import validate_slot_payload")
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(marker.read_text(), "legacy")

    def test_sys_path_remains_unchanged(self):
        before = list(sys.path)
        self.load()
        self.assertEqual(before, sys.path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
