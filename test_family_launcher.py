"""Focused offline launcher guards; mocked host boundary, NOT integration/PG."""
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch
import importlib.util
import unittest


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.host = ModuleType('family_host')
        self.host.build_runtime_factory = Mock()
        self.host.run_once = Mock(return_value={'fixture': 'processed'})
        self.wsgi = ModuleType('family_runtime_wsgi')
        self.wsgi.build_application = Mock(return_value=Mock(return_value=[b'fixture']))
        self.modules = patch.dict('sys.modules', {'family_host': self.host,
                                                'family_runtime_wsgi': self.wsgi})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.socket = patch('socket.create_connection', side_effect=AssertionError('No network'))
        self.socket.start()
        self.addCleanup(self.socket.stop)
        spec = importlib.util.spec_from_file_location('_launcher_fixture',
                                                      Path(__file__).with_name('family_launcher.py'))
        self.launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.launcher)
        self.factory = Mock(return_value=Mock())
        self.host.build_runtime_factory.return_value = self.factory
        scope = dict(sponsor_operator_id='operator', clinic_id='clinic', calendar_id='test',
                     google_account='account', service_id='service', professional_id='professional',
                     unit_id='unit', credential_ref='read-ref')
        self.bootstrap = dict(connect=Mock(side_effect=AssertionError('No DB')),
            cipher=object(), index_key=b'fixture-index', clock=Mock(), app_secret=b'fixture-secret',
            clinic_phone_ids={'clinic':'test-phone'}, routing_revision='fixture',
            read_scope=scope, write_scope=dict(scope, credential_ref='write-ref'),
            pins=dict(expected_source_ref='source', expected_revision=1, expected_config_digest='a'*64),
            ingest_options={'clinic_id':'clinic'}, max_age_seconds=120)

    def configure(self, **gates):
        self.launcher.configure_host(legacy_application=Mock(), bootstrap=self.bootstrap,
                                     enabled=True, **gates)

    def test_import_and_default_off_do_not_construct_or_dispatch(self):
        statuses = []
        self.assertEqual(self.launcher.application({}, lambda s,h:statuses.append(s)),
                         [b'family_host_disabled'])
        self.assertEqual(statuses, ['503 Service Unavailable'])
        for call in (lambda:self.launcher.refresh(period_start=None,period_end=None),
                     lambda:self.launcher.run_once(event_digest='a'*64)):
            with self.assertRaises(PermissionError):call()
        self.host.build_runtime_factory.assert_not_called()
        self.host.run_once.assert_not_called()
        self.wsgi.build_application.assert_not_called()

    def test_disabled_configuration_ignores_no_credentials_and_stays_closed(self):
        self.launcher.configure_host()
        with self.assertRaises(PermissionError):
            self.launcher.run_once(event_digest='a'*64, send=False)
        self.host.build_runtime_factory.assert_not_called()
        with self.assertRaises(RuntimeError):self.configure()

    def test_exact_contract_and_separate_read_write_are_preserved(self):
        bad = dict(self.bootstrap, enabled=True)
        with self.assertRaises(ValueError):
            self.launcher.configure_host(legacy_application=Mock(),bootstrap=bad,enabled=True)
        self.host.build_runtime_factory.assert_not_called()
        self.configure()
        passed = self.host.build_runtime_factory.call_args.kwargs
        self.assertEqual(passed['read_scope']['credential_ref'], 'read-ref')
        self.assertEqual(passed['write_scope']['credential_ref'], 'write-ref')
        self.wsgi.build_application.assert_called_once()
        self.assertIs(self.wsgi.build_application.call_args.kwargs['runtime_factory'], self.factory)
        self.factory.assert_not_called()  # construction is not runtime initialization
        self.assertEqual(self.launcher.application({}, Mock()), [b'fixture'])
        self.host.run_once.assert_not_called()  # ingestion does not dispatch

    def test_missing_write_blocks_even_when_send_is_false(self):
        self.configure(calendar_read=True)
        with self.assertRaisesRegex(PermissionError, 'WRITE'):
            self.launcher.run_once(event_digest='a'*64, send=False)
        self.host.run_once.assert_not_called()
        self.factory.assert_not_called()
        self.launcher.refresh(period_start='fixture-start',period_end='fixture-end')
        self.factory.return_value.refresh.assert_called_once_with(start='fixture-start',end='fixture-end')

    def test_read_and_send_are_independently_default_off(self):
        self.configure(calendar_write=True)
        with self.assertRaisesRegex(PermissionError, 'READ'):
            self.launcher.refresh(period_start=None,period_end=None)
        with self.assertRaisesRegex(PermissionError, 'SEND'):
            self.launcher.run_once(event_digest='a'*64,send=True)
        self.factory.assert_not_called()
        self.host.run_once.assert_not_called()
        self.assertEqual(self.launcher.run_once(event_digest='a'*64), {'fixture':'processed'})
        self.host.run_once.assert_called_once_with(runtime_factory=self.factory,event_digest='a'*64,send=False)

    def test_send_requires_configuration_and_cannot_supply_recipient(self):
        with self.assertRaises(ValueError):self.configure(calendar_write=True,whatsapp_send=True)
        self.bootstrap['sender_environment'] = {'fixture':'never-real'}
        self.configure(calendar_write=True,whatsapp_send=True)
        self.launcher.run_once(event_digest='a'*64,send=True)
        self.host.run_once.assert_called_once_with(runtime_factory=self.factory,event_digest='a'*64,send=True)
        with self.assertRaises(TypeError):
            self.launcher.run_once(event_digest='a'*64,sender='untrusted')
        with self.assertRaises(RuntimeError):self.configure()

    def test_non_boolean_and_inconsistent_gates_are_rejected(self):
        for gates in ({'enabled':1},{'calendar_read':True},{'whatsapp_send':True}):
            with self.subTest(gates=gates), self.assertRaises(ValueError):
                self.launcher.configure_host(**gates)
        self.host.build_runtime_factory.assert_not_called()

    def test_real_host_factory_remains_lazy_and_keeps_separate_scopes(self):
        spec = importlib.util.spec_from_file_location('_real_host_fixture',
                                                      Path(__file__).with_name('family_host.py'))
        real = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(real)
        self.host.build_runtime_factory = real.build_runtime_factory
        self.configure()
        self.bootstrap['connect'].assert_not_called()
        self.bootstrap['clock'].assert_not_called()
        self.assertEqual(self.bootstrap['read_scope']['credential_ref'], 'read-ref')
        self.assertEqual(self.bootstrap['write_scope']['credential_ref'], 'write-ref')
        with self.assertRaises(PermissionError):
            self.launcher.run_once(event_digest='a'*64, send=False)
        self.bootstrap['connect'].assert_not_called()


if __name__ == '__main__':
    unittest.main()
