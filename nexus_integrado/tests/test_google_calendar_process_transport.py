"""Real harmless children only; actual network worker is NEVER launched."""
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import time
import unittest
from unittest.mock import patch

from nexus_adaptacao import google_calendar_process_transport as process_transport
from tests import test_google_calendar_write_transport as candidate_fixture

_SYNTHETIC = Path(__file__).resolve().parent / 'fixtures/calendar_process_synthetic_worker.py'
_SYNTHETIC_SHA = 'e2652cd1debafe23beef111306577752fe30528aa8067e5a8ad18ae8d6b2283a'


class ProcessConfigurationTests(unittest.TestCase):
    def test_fixed_production_helper_hash_matches(self):
        self.assertEqual(hashlib.sha256(process_transport._HELPER.read_bytes()).hexdigest(),
                         process_transport._HELPER_SHA256)

    def test_explicit_bounds_and_acceptance_types(self):
        for values in ({'deadline_seconds': 0}, {'deadline_seconds': float('nan')},
                       {'deadline_seconds': float('inf')}, {'deadline_seconds': True},
                       {'deadline_seconds': 11}, {'host_process_execution_accepted': 1}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                process_transport.GoogleCalendarProcessTransport(
                    allowed_calendar_id='success@example.invalid', **values)


@unittest.skipUnless(os.environ.get('NEXUS_CREATE_DEPENDENCY_FIXTURE'),
                     'Exact PR64 fixture required; no network helper ever executed')
class ProcessTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        candidate_fixture.TransportTests.setUpClass()
        cls.w = candidate_fixture.TransportTests.w
        if hashlib.sha256(_SYNTHETIC.read_bytes()).hexdigest() != _SYNTHETIC_SHA:
            raise AssertionError('Synthetic helper source mismatch')

    @classmethod
    def tearDownClass(cls):
        candidate_fixture.TransportTests.tearDownClass()

    def setUp(self):
        self.children = []
        self.calls = []
        real_popen = subprocess.Popen
        def harmless_only(args, **kwargs):
            # Even a regression in a test patch must not launch production HTTP.
            self.assertEqual(args[-1], str(_SYNTHETIC))
            self.assertEqual(args[1:-1], ['-I', '-S', '-B'])
            self.calls.append((args, kwargs))
            child = real_popen(args, **kwargs)
            self.children.append(child)
            return child
        for patched in (patch.object(process_transport, '_HELPER', _SYNTHETIC),
                        patch.object(process_transport, '_HELPER_SHA256', _SYNTHETIC_SHA),
                        patch.object(process_transport.subprocess, 'Popen', side_effect=harmless_only),
                        patch.object(socket, 'socket', side_effect=AssertionError('Network forbidden'))):
            patched.start()
            self.addCleanup(patched.stop)
        self.token = 'SYNTHETIC-PRIVATE-PIPE-' + 'x' * 32

    def invoke(self, mode='success', *, deadline=1.0, enabled=True, accepted=True, event_id=None):
        calendar = mode + '@example.invalid'
        request = self.w.HttpRequest('GET',
            'https://www.googleapis.com/calendar/v3/calendars/' + mode
            + '%40example.invalid/events/' + (event_id or 'a' * 64),
            {'Authorization': 'Bearer ' + self.token, 'Accept': 'application/json'})
        client = process_transport.GoogleCalendarProcessTransport(
            allowed_calendar_id=calendar, enabled=enabled,
            host_process_execution_accepted=accepted, deadline_seconds=deadline)
        result = client(request)
        for child in self.children:
            self.assertIsNotNone(child.returncode)
            self.assertTrue(child.stdin.closed)
            self.assertTrue(child.stdout.closed)
            with self.assertRaises(ChildProcessError):
                os.waitpid(child.pid, os.WNOHANG)
        return result

    def test_default_gates_prevent_any_child(self):
        self.assertEqual(self.invoke(enabled=False).status, 0)
        self.assertEqual(self.invoke(accepted=False).status, 0)
        self.assertFalse(self.children)

    def test_isolated_startup_clean_environment_and_private_pipes(self):
        with patch.dict(os.environ, {'NEXUS_SYNTHETIC_SECRET': 'must-not-leak',
                                     'PYTHONPATH': '/must/not/be/imported'}):
            result = self.invoke()
        self.assertEqual(result.status, 200)
        self.assertEqual(result.body, {'isolated': 1, 'no_site': 1, 'no_bytecode': True,
            'secret': None, 'pythonpath': None, 'app_loaded': False, 'cwd': '/'})
        args, kwargs = self.calls[0]
        self.assertNotIn(self.token, repr(args))
        self.assertNotIn(self.token, repr(kwargs['env']))
        self.assertEqual(kwargs['env'], {'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8'})
        self.assertTrue(kwargs['close_fds'])
        self.assertFalse(kwargs['shell'])
        self.assertNotIn('preexec_fn', kwargs)
        self.assertNotIn('pass_fds', kwargs)
        self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
        self.assertEqual(kwargs['stdin'], subprocess.PIPE)
        self.assertEqual(kwargs['stdout'], subprocess.PIPE)
        self.assertEqual(len(self.calls), 1)

    def test_hang_killed_reaped_unknown_without_retry(self):
        start = time.monotonic()
        self.assertEqual(self.invoke('hang', deadline=0.15).status, 0)
        self.assertLess(time.monotonic() - start, 3)  # smoke, not an OS latency SLA
        self.assertEqual(len(self.children), 1)
        self.assertLess(self.children[0].returncode, 0)

    def test_partial_output_killed_and_reaped(self):
        self.assertEqual(self.invoke('partial', deadline=0.15).status, 0)
        self.assertLess(self.children[0].returncode, 0)

    def test_valid_output_without_exit_still_times_out(self):
        self.assertEqual(self.invoke('valid-then-hang', deadline=0.15).status, 0)
        self.assertLess(self.children[0].returncode, 0)

    def test_malformed_empty_duplicate_status_and_exit_failure_unknown(self):
        for mode in ('malformed', 'empty', 'duplicate', 'invalid-status', 'failure'):
            with self.subTest(mode=mode):
                self.assertEqual(self.invoke(mode).status, 0)
        self.assertEqual(len(self.children), 5)

    def test_oversize_output_is_unknown_and_reaped(self):
        self.assertEqual(self.invoke('oversize').status, 0)
        self.assertEqual(len(self.children), 1)

    def test_helper_hash_mismatch_prevents_spawn(self):
        with patch.object(process_transport, '_HELPER_SHA256', '0' * 64):
            self.assertEqual(self.invoke().status, 0)
        self.assertFalse(self.children)

    def test_host_inheritable_descriptor_is_closed_in_child(self):
        import fcntl
        import tempfile
        with tempfile.TemporaryFile() as source:
            fd = fcntl.fcntl(source.fileno(), fcntl.F_DUPFD, 100)
            try:
                os.set_inheritable(fd, True)
                result = self.invoke('fd', event_id=f'{fd:064x}')
                self.assertEqual(result.body, {'inherited_fd': False})
                os.fstat(fd)  # parent descriptor remains intact
            finally:
                os.close(fd)

    def test_child_stderr_secret_discarded(self):
        result = self.invoke('stderr')
        self.assertEqual(result.status, 200)
        self.assertNotIn(self.token, repr(result))
        self.assertEqual(self.calls[0][1]['stderr'], subprocess.DEVNULL)

    def test_popen_failure_unknown_no_retry(self):
        with patch.object(process_transport.subprocess, 'Popen',
                          side_effect=OSError('synthetic upstream private details')) as spawn:
            self.assertEqual(self.invoke().status, 0)
            spawn.assert_called_once()
        self.assertFalse(self.children)

    def test_decode_crossing_deadline_is_unknown(self):
        original = process_transport.json.loads
        def slow_decode(*args, **kwargs):
            time.sleep(0.2)
            return original(*args, **kwargs)
        with patch.object(process_transport.json, 'loads', side_effect=slow_decode):
            self.assertEqual(self.invoke(deadline=0.15).status, 0)

    def test_selector_close_failure_still_kills_reaps_and_never_applies(self):
        original_factory = process_transport.selectors.DefaultSelector
        def faulty_selector():
            selector = original_factory()
            original_close = selector.close
            def fail_close():
                original_close()
                raise RuntimeError('private cleanup details')
            selector.close = fail_close
            return selector
        for mode in ('success', 'hang'):
            with self.subTest(mode=mode), patch.object(
                    process_transport.selectors, 'DefaultSelector', side_effect=faulty_selector):
                with self.assertRaises(process_transport.CalendarTransportUnavailable) as raised:
                    self.invoke(mode, deadline=0.15)
                self.assertEqual(str(raised.exception), 'Calendar process cleanup unavailable')
                self.assertIsNone(raised.exception.__cause__)
                child = self.children[-1]
                self.assertIsNotNone(child.returncode)
                self.assertTrue(child.stdin.closed)
                self.assertTrue(child.stdout.closed)
                with self.assertRaises(ChildProcessError):
                    os.waitpid(child.pid, os.WNOHANG)
                if mode == 'hang':
                    self.assertLess(child.returncode, 0)

    def test_invalid_request_never_spawns(self):
        calendar = 'success@example.invalid'
        client = process_transport.GoogleCalendarProcessTransport(
            allowed_calendar_id=calendar, enabled=True, host_process_execution_accepted=True)
        self.assertEqual(client(object()).status, 0)
        self.assertFalse(self.children)
