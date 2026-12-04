"""Verify SHA-256 reviewed-source boundaries without starting PostgreSQL."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import change_schema_source_pins as pins
from build_change_schema_delta import build, read_verified, CANCEL_BLOB


class SourcePinTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp)
        self.relative = "review/source.sql"
        self.data = b"SELECT 1;\n"
        self.blob = "a" * 40
        self.path = self.root / self.relative
        self.path.parent.mkdir()
        self.path.write_bytes(self.data)
        self.manifest = {"source_commit": pins.SOURCE_COMMIT,
                         "files": [{"path": self.relative, "git_blob": self.blob}]}
        self.enterContext(patch.object(pins, "PINS", {
            self.relative: (self.blob, hashlib.sha256(self.data).hexdigest())}))

    def test_original_bytes_pass(self):
        pins.verify_manifest(self.root, self.manifest)

    def test_changed_bytes_fail(self):
        self.path.write_bytes(b"SELECT 2;\n")
        with self.assertRaises(ValueError):
            pins.verify_manifest(self.root, self.manifest)

    def test_wrong_historical_identity_fails(self):
        self.manifest["files"][0]["git_blob"] = "b" * 40
        with self.assertRaises(ValueError):
            pins.verify_manifest(self.root, self.manifest)

    def test_wrong_commit_fails(self):
        self.manifest["source_commit"] = "b" * 40
        with self.assertRaises(ValueError):
            pins.verify_manifest(self.root, self.manifest)

    def test_duplicate_entries_fail(self):
        self.manifest["files"].append(dict(self.manifest["files"][0]))
        with self.assertRaises(ValueError):
            pins.verify_manifest(self.root, self.manifest)

    def test_symlink_fails(self):
        original = self.path.with_name("original.sql")
        self.path.rename(original)
        self.path.symlink_to(original)
        with self.assertRaises(ValueError):
            pins.verify_manifest(self.root, self.manifest)


class RealReviewedSourceTests(unittest.TestCase):
    def test_legacy_manifest_inventory_unchanged(self):
        manifest = json.loads((ROOT / "docs/evidence/change-migration-source-manifest-20261114.json").read_text())
        self.assertEqual(manifest["source_commit"], pins.SOURCE_COMMIT)
        self.assertEqual(len(pins.PINS), 19)
        self.assertEqual({x["path"]: x["git_blob"] for x in manifest["files"]},
                         {k: v[0] for k, v in pins.PINS.items()})

    def test_reviewed_delta_bytes_unchanged(self):
        result = build(ROOT)
        expected = ROOT / "nexus_integrado/sql/change_test_schema_delta_REVIEW_ONLY.sql"
        self.assertEqual(result.encode(), expected.read_bytes())

    def test_mutated_reviewed_sql_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nexus_integrado/sql/family_cancel_integration_v3.sql"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"SELECT 2;\n")
            with self.assertRaises(ValueError):
                read_verified(path, CANCEL_BLOB)
