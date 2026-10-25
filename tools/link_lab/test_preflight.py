"""Tests only for lab preflight; not PostgreSQL evidence."""
import importlib.util
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('probe', Path(__file__).with_name('run_pg.py'))
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class PreflightTests(unittest.TestCase):
    def test_default_is_off_and_does_not_import_driver(self):
        with patch.object(probe, 'validate_target', side_effect=AssertionError('unexpected connection')):
            self.assertEqual(probe.main([]), 0)

    def test_remote_target_and_non_lab_database_rejected(self):
        with self.assertRaises(ValueError):
            probe.validate_target('db.example.com', 'nexus_link_lab_0123456789abcdef')
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, 'isolated_database'):
                probe.validate_target(directory, 'postgres')

    def test_regular_file_does_not_pass_as_socket(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, '.s.PGSQL.5432').touch()
            with self.assertRaisesRegex(ValueError, 'socket_required'):
                probe.validate_target(directory, 'nexus_link_lab_0123456789abcdef')

    def test_local_socket_and_isolated_name_pass_preflight_only(self):
        try:
            sock = socket.socket(socket.AF_UNIX)
        except PermissionError:
            self.skipTest('environment prohibits AF_UNIX sockets; positive socket check UNVERIFIED')
        with tempfile.TemporaryDirectory() as directory, sock:
            sock.bind(str(Path(directory, '.s.PGSQL.5432')))
            probe.validate_target(directory, 'nexus_link_lab_0123456789abcdef')

    def test_source_drift_blocks_before_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'source.py').write_text('changed\n')
            (root/'sources.json').write_text(json.dumps({'files': [
                {'path': 'source.py', 'blob_sha': '0'*40}]}))
            with patch.object(probe, 'HERE', root), patch.object(probe, 'ROOT', root):
                with self.assertRaisesRegex(ValueError, 'source_mismatch'):
                    probe.check_sources()


if __name__ == '__main__':
    unittest.main()
