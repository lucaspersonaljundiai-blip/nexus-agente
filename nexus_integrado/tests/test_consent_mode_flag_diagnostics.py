"""Offline tests for the top-level consent-only mode switch (no providers)."""
import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from nexus_adaptacao import operator_supervisor_wsgi as subject
from nexus_adaptacao.family_consent_only import ENABLE


class ConsentModeFlagTests(unittest.TestCase):
    def invoke(self, flag):
        env = {ENABLE: flag}
        app = subject.OperatorSupervisorApplication(env)
        # Synthetic worker passes the local guard without starting Gunicorn.
        app.initialize_worker(SimpleNamespace(cfg=SimpleNamespace(workers=1, threads=2, preload_app=False)))
        statuses = []
        def start(status, headers):
            statuses.append(status)
        with self.assertLogs('nexus.operator.supervisor', level='WARNING') as captured:
            result = b''.join(app({'PATH_INFO': '/webhooks/whatsapp',
                                   'REQUEST_METHOD': 'POST'}, start))
        return statuses[0], result, captured.output

    def test_invalid_false_literal_rejected_without_value_leak(self):
        status, body, logs = self.invoke('false')
        self.assertTrue(status.startswith('503'))
        self.assertIn(b'supervisor_unavailable', body)
        self.assertNotIn('false', ''.join(logs))

    def test_invalid_whitespace_rejected_without_value_leak(self):
        status, body, logs = self.invoke(' 1 ')
        self.assertTrue(status.startswith('503'))
        self.assertIn('reason=invalid_consent_mode', ''.join(logs))
        self.assertNotIn(' 1 ', ''.join(logs))


    def test_invalid_uppercase_rejected(self):
        status, body, logs = self.invoke('TRUE')
        self.assertTrue(status.startswith('503'))
        self.assertIn(b'supervisor_unavailable', body)
        self.assertIn('reason=invalid_consent_mode', ''.join(logs))
        self.assertNotIn('TRUE', ''.join(logs))

    def test_invalid_numeric_flag_rejected(self):
        status, body, logs = self.invoke('2')
        self.assertTrue(status.startswith('503'))
        self.assertIn(b'supervisor_unavailable', body)
        self.assertIn('reason=invalid_consent_mode', ''.join(logs))
        self.assertNotIn('=2', ''.join(logs))

    def test_enabled_mode_dispatches_to_consent_handler(self):
        app = subject.OperatorSupervisorApplication({ENABLE: '1'})
        app.initialize_worker(SimpleNamespace(cfg=SimpleNamespace(
            workers=1, threads=2, preload_app=False)))
        statuses = []
        def start(status, headers):
            statuses.append(status)
        from nexus_adaptacao import family_consent_only as consent
        with patch.object(consent, 'application', return_value=[b'consent-route']) as route:
            body = b''.join(app({'PATH_INFO': '/webhooks/whatsapp',
                                 'REQUEST_METHOD': 'POST'}, start))
        self.assertEqual(body, b'consent-route')
        route.assert_called_once()

    def test_disabled_mode_does_not_dispatch_consent_handler(self):
        app = subject.OperatorSupervisorApplication({ENABLE: '0'})
        app.initialize_worker(SimpleNamespace(cfg=SimpleNamespace(
            workers=1, threads=2, preload_app=False)))
        statuses = []
        def start(status, headers):
            statuses.append(status)
        from nexus_adaptacao import family_consent_only as consent
        with patch.object(consent, 'application') as route:
            body = b''.join(app({'PATH_INFO': '/webhooks/whatsapp',
                                 'REQUEST_METHOD': 'POST'}, start))
        self.assertTrue(statuses[0].startswith('503'))
        self.assertIn(b'supervisor_unavailable', body)
        route.assert_not_called()


if __name__ == '__main__':
    unittest.main()
