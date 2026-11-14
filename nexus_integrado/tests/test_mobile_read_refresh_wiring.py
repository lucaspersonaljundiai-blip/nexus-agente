"""Synthetic composition checks; no real Google, PostgreSQL or credential access."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / 'nexus_adaptacao' / 'mobile_read_refresh.py'


class Tests(unittest.TestCase):
    def setUp(self):
        self.env = {'NEXUS_GOOGLE_READ_REFRESH_ENABLED': '1',
                    'NEXUS_GOOGLE_MOBILE_READ_CHECK_ENABLED': '1',
                    'NEXUS_GOOGLE_CLIENT_ID': 'synthetic-client',
                    'NEXUS_GOOGLE_CLIENT_SECRET': 'synthetic-secret'}
        self.reader = Mock(return_value='synthetic-reader')
        self.factory = Mock(return_value=self.reader)
        self.exchange = Mock(return_value=Mock())
        self.page = Mock(return_value={'synthetic': True})
        host = types.ModuleType('fixture.google_host_read_reader')
        host.OperatorReadReaderFactory = self.factory
        refresh = types.ModuleType('fixture.google_read_refresh_pg')
        refresh.GoogleReadTokenExchange = self.exchange
        readonly = types.ModuleType('fixture.google_readonly')
        readonly._http_get_json = self.page
        self.modules = patch.dict(sys.modules, {
            'fixture.google_host_read_reader': host,
            'fixture.google_read_refresh_pg': refresh,
            'fixture.google_readonly': readonly})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        spec = importlib.util.spec_from_file_location('fixture.mobile_read_refresh', SOURCE)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def build(self, oauth=None):
        return self.module.build_refresh_reader(oauth, env=self.env)

    def test_preserves_one_factory_across_backend_reconstruction(self):
        for oauth in (object(), object()):
            self.assertEqual(self.build(oauth), 'synthetic-reader')
        self.assertEqual(self.factory.call_count, 1)
        self.assertEqual(self.exchange.call_count, 1)
        self.assertFalse(self.page.called)

    def test_refresh_and_mobile_flags_required(self):
        for flag in ('NEXUS_GOOGLE_READ_REFRESH_ENABLED',
                     'NEXUS_GOOGLE_MOBILE_READ_CHECK_ENABLED'):
            with self.subTest(flag=flag):
                self.env[flag] = '0'
                with self.assertRaises(PermissionError): self.build()
                self.env[flag] = '1'
        self.assertFalse(self.factory.called)

    def test_mutually_exclusive_pilot_refresh(self):
        self.env['NEXUS_OPERATOR_PILOT_REFRESH_ENABLED'] = '1'
        with self.assertRaises(PermissionError): self.build()
        self.assertFalse(self.factory.called)

    def test_configuration_change_does_not_discard_existing_holds(self):
        self.build()
        self.env['NEXUS_GOOGLE_CLIENT_SECRET'] = 'changed-synthetic-secret'
        with self.assertRaises(PermissionError): self.build()
        self.assertEqual(self.factory.call_count, 1)
        with self.assertRaises(PermissionError):
            self.exchange.call_args.kwargs['guard']()

    def test_page_guard_checks_before_provider_call(self):
        self.build()
        page = self.factory.call_args.kwargs['page_loader']
        self.env['NEXUS_GOOGLE_MOBILE_READ_CHECK_ENABLED'] = '0'
        with self.assertRaises(PermissionError): page('synthetic', {})
        self.assertFalse(self.page.called)

    def test_page_guard_discards_inflight_configuration_change(self):
        self.build()
        def changed(*args):
            self.env['NEXUS_GOOGLE_BINDINGS_JSON'] = 'changed'
            return {}
        self.page.side_effect = changed
        with self.assertRaises(PermissionError):
            self.factory.call_args.kwargs['page_loader']('synthetic', {})

    def test_exchange_failure_keeps_factory(self):
        self.reader.side_effect = PermissionError('synthetic uncertain exchange')
        for _ in range(2):
            with self.assertRaises(PermissionError): self.build()
        self.assertEqual(self.factory.call_count, 1)


if __name__ == '__main__':
    unittest.main()
