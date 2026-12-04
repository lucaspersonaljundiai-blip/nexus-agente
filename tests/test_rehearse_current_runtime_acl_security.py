"""Tests for the ACL rehearsal command boundary; no database is started."""
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from scripts.rehearse_current_runtime_acl import PG_PROGRAMS, verified_pg_programs, disposable_child_environment


@unittest.skipUnless(os.name == "posix", "POSIX permission boundary")
class VerifiedPostgresProgramTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.bin = Path(self.tmp) / "bin"
        self.bin.mkdir(mode=stat.S_IRWXU)
        for name in PG_PROGRAMS:
            path = self.bin / name
            path.write_text("synthetic executable fixture\n")
            path.chmod(stat.S_IRWXU)

    def test_accepts_fixed_names_only_in_private_directory(self):
        (self.bin / "other").write_text("not an allowed program")
        result = verified_pg_programs(self.bin)
        self.assertEqual(set(result), set(PG_PROGRAMS))
        self.assertEqual(result["postgres"], str(self.bin.resolve() / "postgres"))

    def test_rejects_group_writable_binary(self):
        (self.bin / "postgres").chmod(stat.S_IRWXU | stat.S_IWGRP)
        with self.assertRaises(PermissionError):
            verified_pg_programs(self.bin)

    def test_rejects_group_writable_binary_directory(self):
        self.bin.chmod(stat.S_IRWXU | stat.S_IWGRP)
        with self.assertRaises(PermissionError):
            verified_pg_programs(self.bin)

    def test_rejects_symlink_in_place_of_executable(self):
        path = self.bin / "pg_ctl"
        path.unlink()
        path.symlink_to(self.bin / "postgres")
        with self.assertRaises(PermissionError):
            verified_pg_programs(self.bin)

    def test_rejects_missing_binary(self):
        (self.bin / "initdb").unlink()
        with self.assertRaises(FileNotFoundError):
            verified_pg_programs(self.bin)

    def test_rejects_nonexecutable_binary(self):
        (self.bin / "createdb").chmod(stat.S_IRUSR | stat.S_IWUSR)
        with self.assertRaises(PermissionError):
            verified_pg_programs(self.bin)

    def test_child_environment_does_not_inherit_ambient_authority(self):
        programs = verified_pg_programs(self.bin)
        with patch.dict(os.environ, {
            "PGHOST": "remote.invalid", "PGOPTIONS": "fixture", "PGPASSWORD": "synthetic",
            "LD_PRELOAD": "/untrusted/fixture", "PYTHONPATH": "/untrusted/fixture",
            "NEXUS_GOOGLE_CLIENT_SECRET": "synthetic", "PATH": "/untrusted/fixture"
        }, clear=True):
            env = disposable_child_environment(programs, Path(self.tmp), "16.15")
            self.assertEqual(set(env), {"PATH", "HOME", "LANG",
                "NEXUS_ALLOW_DISPOSABLE_PG", "NEXUS_DISPOSABLE_PG_VERSION"})
            self.assertEqual(env["PATH"], str(self.bin.resolve()) + os.pathsep + os.defpath)
            self.assertEqual(os.environ["PATH"], "/untrusted/fixture")

    def test_rejects_unreviewed_version(self):
        with self.assertRaises(PermissionError):
            disposable_child_environment(verified_pg_programs(self.bin), Path(self.tmp), "unreviewed")

    def test_rejects_nonprivate_working_directory(self):
        shared = Path(self.tmp) / "shared"
        shared.mkdir(mode=stat.S_IRWXU)
        shared.chmod(stat.S_IRWXU | stat.S_IRGRP)
        with self.assertRaises(PermissionError):
            disposable_child_environment(verified_pg_programs(self.bin), shared, "16.15")
