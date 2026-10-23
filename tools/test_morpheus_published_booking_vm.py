"""Negative runner guards: invalid input must never launch a VM."""
import contextlib
import io
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

import run_morpheus_published_booking_vm as runner


class RunnerGuards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'initramfs.cpio.gz').write_bytes(b'invalid-image')
        self.argv = ['runner', '--package-root', str(self.root), '--vm-dir', str(self.root),
            '--output', str(self.root / 'out'), '--opt-in', runner.OPT_IN]

    def refuses(self, error, *, argv=None, env=None):
        with patch.object(runner.sys, 'argv', argv or self.argv), \
                patch.dict(os.environ, env or {}, clear=True), \
                patch.object(runner.subprocess, 'Popen') as spawn, \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(error):
                runner.main()
            spawn.assert_not_called()
        self.assertFalse((self.root / 'out').exists())

    def test_wrong_opt_in_never_starts_vm(self):
        self.refuses(SystemExit, argv=self.argv[:-1] + ['not-authorized'])

    def test_ambient_postgres_target_never_starts_vm(self):
        self.refuses(SystemExit, env={'PGHOST': 'example.invalid'})

    def test_corrupt_image_never_starts_vm(self):
        self.refuses(OSError)

    def test_occupied_port_never_attaches_to_existing_database(self):
        with socket.socket() as occupied:
            occupied.bind(('127.0.0.1', runner.PORT))
            self.refuses(OSError)


if __name__ == '__main__':
    unittest.main()
