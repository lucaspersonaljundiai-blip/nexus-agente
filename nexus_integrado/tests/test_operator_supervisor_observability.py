"""Offline diagnostic labels; no DB, provider, real credentials or START."""
import io
import json
import os
import unittest
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch
from nexus_adaptacao.operator_supervisor_control import OperatorSupervisorControl
from nexus_adaptacao.operator_supervisor_wsgi import OperatorSupervisorApplication, ENABLE_SETTING

LOGGER = 'nexus.operator.supervisor'
PREFIX = 'NEXUS_SUPERVISOR_UNAVAILABLE reason='
SECRET = 'synthetic-secret-person@example.invalid-cookie-token'

class Tests(unittest.TestCase):
    def setUp(self):
        self.env = {'PATH_INFO':'/webhooks/whatsapp', 'REQUEST_METHOD':'POST',
                    'HTTP_COOKIE':SECRET, 'HTTP_AUTHORIZATION':SECRET,
                    'QUERY_STRING':SECRET, 'wsgi.input':io.BytesIO(SECRET.encode())}
        self.app = OperatorSupervisorApplication({ENABLE_SETTING:'1', 'NEXUS_SECRET':SECRET})
        self.app.initialize_worker(SimpleNamespace(cfg=SimpleNamespace(
            workers=1, threads=2, preload_app=False)))
        self.addCleanup(self.app.close)
        self.compose = patch.object(self.app, '_compose')
        self.builder = self.compose.start()
        self.addCleanup(self.compose.stop)

    def call(self, app=None):
        out = {}
        body = b''.join((app or self.app)(self.env,
            lambda status, headers: out.update(status=status, headers=dict(headers))))
        out['body'] = json.loads(body)
        self.assertNotIn(SECRET, repr(out))
        self.assertEqual(self.env['wsgi.input'].tell(), 0)
        return out

    def unavailable(self, out):
        self.assertEqual(out['status'], '503 Service Unavailable')
        self.assertEqual(out['body'], {'error':'supervisor_unavailable'})

    def records(self, captured, reason):
        self.assertEqual(len(captured.records), 1)
        record = captured.records[0]
        self.assertEqual(record.getMessage(), PREFIX + reason)
        self.assertEqual(record.args, ())
        self.assertIsNone(record.exc_info)
        self.assertIsNone(record.stack_info)
        self.assertNotIn(SECRET, repr(record.__dict__))

    def test_composition_failure_label_excludes_exception_and_request(self):
        self.builder.side_effect = RuntimeError(SECRET)
        with self.assertLogs(LOGGER, 'WARNING') as captured:
            self.unavailable(self.call())
        self.records(captured, 'composition_failed')
        self.assertIsNone(self.app._control)
        self.assertIsNone(self.app._fingerprint)

    def test_not_started_label_does_not_read_body_or_start(self):
        control = OperatorSupervisorControl.__new__(OperatorSupervisorControl)
        control._pid, control._closed, control._worker_ready = os.getpid(), False, True
        control._lock, control._host = Lock(), None
        with patch.object(control, '_start') as start:
            with self.assertLogs(LOGGER, 'WARNING') as captured:
                self.unavailable(self.call(control))
            start.assert_not_called()
        self.records(captured, 'supervisor_not_started')
        self.assertIsNone(control._host)

    def test_disabled_gate_is_not_misclassified_as_composition(self):
        self.app._env[ENABLE_SETTING] = '0'
        with self.assertNoLogs(LOGGER, 'WARNING'):
            self.unavailable(self.call())
        self.builder.assert_not_called()

    def test_worker_guard_is_not_misclassified_as_composition(self):
        self.app._worker = None
        with self.assertNoLogs(LOGGER, 'WARNING'):
            self.unavailable(self.call())
        self.builder.assert_not_called()

    def test_dispatch_exception_is_not_misclassified_as_composition(self):
        self.builder.return_value = Mock(side_effect=RuntimeError(SECRET))
        with self.assertNoLogs(LOGGER, 'WARNING'):
            self.unavailable(self.call())
        self.builder.assert_called_once()

    def test_liveness_does_not_compose_or_claim_readiness(self):
        self.env['PATH_INFO'], self.env['REQUEST_METHOD'] = '/healthz', 'GET'
        with self.assertNoLogs(LOGGER, 'WARNING'):
            out = self.call()
        self.assertEqual(out['status'], '200 OK')
        self.assertEqual(out['body'], {'alive':True, 'production_ready':False})
        self.builder.assert_not_called()

if __name__ == '__main__': unittest.main()
