"""Focused offline extraction tests; no DB, provider, server or real custody."""
import importlib
import io
import os
import socket
import sys
import zoneinfo  # Prime stdlib platform setup, not application/custody modules.
from contextlib import ExitStack
from types import ModuleType
import unittest
from unittest.mock import Mock, patch


class ForbiddenEnvironment:
    def __getitem__(self, key):
        raise AssertionError('Import must not read environment')

    def get(self, *args):
        raise AssertionError('Import must not read environment')

    def __iter__(self):
        raise AssertionError('Import must not inspect environment')


def fake_module(name, **attributes):
    result = ModuleType(name)
    result.__dict__.update(attributes)
    return result


class SafeLegacyMountTests(unittest.TestCase):
    def fresh_modules(self, stack):
        stack.enter_context(patch.dict(sys.modules))
        for name in tuple(sys.modules):
            if name in ('family_bootstrap', 'family_launcher') or name.startswith('nexus_adaptacao'):
                del sys.modules[name]

    def block_io(self, stack):
        for target in ('builtins.open', 'socket.socket', 'socket.create_connection'):
            stack.enter_context(patch(target, side_effect=AssertionError('No application I/O')))

    @staticmethod
    def request(application, path, query='', method='GET'):
        captured = {}
        def start(status, headers):
            captured.update(status=status, headers=dict(headers))
        body = b''.join(application({'PATH_INFO': path, 'REQUEST_METHOD': method,
            'QUERY_STRING': query, 'wsgi.input': io.BytesIO(b'')}, start))
        return captured['status'], captured['headers'], body

    def test_cold_import_has_no_environment_startup_or_io(self):
        # Cold application/package import; stdlib platform initialization above
        # may read Python/TZ configuration, not NEXUS application custody.
        with ExitStack() as stack:
            self.fresh_modules(stack)
            self.block_io(stack)
            stack.enter_context(patch.object(os, 'environ', ForbiddenEnvironment()))
            output = stack.enter_context(patch('sys.stdout', new_callable=io.StringIO))
            error = stack.enter_context(patch('sys.stderr', new_callable=io.StringIO))
            app = importlib.import_module('nexus_adaptacao.meta_webhook_application')
            bootstrap = importlib.import_module('family_bootstrap')
            self.assertTrue(callable(app.application))
            self.assertTrue(callable(bootstrap.create_application))
            for module in ('meta_webhook_wsgi', 'meta_config_startup_audit',
                           'family_pilot_smoke', 'meta_test_reply_once',
                           'google_integration_runtime'):
                self.assertNotIn('nexus_adaptacao.' + module, sys.modules)
            self.assertEqual(output.getvalue(), '')
            self.assertEqual(error.getvalue(), '')

    def test_old_entrypoint_keeps_startup_hooks_and_reexports(self):
        # Existing startup is deliberately simulated, never executed against providers.
        with ExitStack() as stack:
            self.fresh_modules(stack)
            self.block_io(stack)
            stack.enter_context(patch.object(os, 'environ', {}))
            audits = fake_module('nexus_adaptacao.meta_config_startup_audit',
                                 emit_once=Mock(), emit_database_once=Mock())
            google = fake_module('nexus_adaptacao.google_integration_runtime',
                                 audit_configuration=Mock())
            stubs = {audits.__name__: audits, google.__name__: google}
            for name in ('family_contacts_pg', 'family_pilot_pg',
                         'family_pilot_send_once', 'family_pilot_buttons'):
                full = 'nexus_adaptacao.' + name
                stubs[full] = fake_module(full)
            stack.enter_context(patch.dict(sys.modules, stubs))
            legacy = importlib.import_module('nexus_adaptacao.meta_webhook_wsgi')
            pure = importlib.import_module('nexus_adaptacao.meta_webhook_application')
            audits.emit_once.assert_called_once_with({})
            audits.emit_database_once.assert_called_once_with({})
            google.audit_configuration.assert_called_once_with({})
            for name in ('PATH', 'HEALTH_PATH', 'MAX_BODY', '_COMMON', '_answer', 'application'):
                self.assertIs(getattr(legacy, name), getattr(pure, name))

    def test_bootstrap_mounts_safe_default_and_preserves_legacy_get(self):
        with ExitStack() as stack:
            self.fresh_modules(stack)
            self.block_io(stack)
            bootstrap = importlib.import_module('family_bootstrap')
            launcher = fake_module('family_launcher', configure_host=Mock(), application=object())
            google = fake_module('nexus_adaptacao.google_integration_runtime',
                                ROUTES={'/oauth/google/status'}, application=Mock(return_value=[b'oauth-fixture']))
            stack.enter_context(patch.dict(sys.modules, {
                launcher.__name__: launcher, google.__name__: google}))
            configuration = object()
            dependencies = {'fixture': 'not real custody'}
            load_config = stack.enter_context(patch.object(bootstrap, 'load_configuration', return_value=configuration))
            load_bootstrap = stack.enter_context(patch.object(bootstrap, 'load_bootstrap', return_value=dependencies))
            forbidden = ForbiddenEnvironment()
            self.assertIs(bootstrap.create_application('never-read', environment=forbidden), launcher.application)
            load_config.assert_not_called()
            load_bootstrap.assert_not_called()
            self.assertNotIn('nexus_adaptacao.meta_webhook_application', sys.modules)
            launcher.configure_host.reset_mock()
            family_environment = {'fixture': 'family-only'}
            self.assertIs(bootstrap.create_application('fixture.json', environment=family_environment,
                           enabled=True), launcher.application)
            pure = importlib.import_module('nexus_adaptacao.meta_webhook_application')
            launcher.configure_host.assert_called_once_with(legacy_application=pure.application,
                bootstrap=dependencies, enabled=True, calendar_read=False, calendar_write=False)
            load_bootstrap.assert_called_once_with(family_environment, configuration)
            self.assertNotIn('nexus_adaptacao.meta_webhook_wsgi', sys.modules)
            with patch.object(os, 'environ', {'NEXUS_META_PROBE_ENABLED': '1',
                                            'NEXUS_META_VERIFY_TOKEN': 't' * 32}):
                query = 'hub.mode=subscribe&hub.verify_token=' + 't' * 32 + '&hub.challenge=123456'
                status, headers, body = self.request(pure.application, '/webhooks/whatsapp', query)
                self.assertEqual((status, body), ('200 OK', b'123456'))
                self.assertEqual(headers['Cache-Control'], 'no-store')
                self.assertEqual(self.request(pure.application, '/webhooks/whatsapp', query.replace('123456', 'bad'))[0], '403 Forbidden')
                self.assertEqual(self.request(pure.application, '/healthz')[::2], ('200 OK', b'alive'))
                self.assertEqual(self.request(pure.application, '/healthz', method='HEAD')[::2], ('200 OK', b''))
            with patch.object(os, 'environ', {}):
                self.assertEqual(self.request(pure.application, '/webhooks/whatsapp')[0], '503 Service Unavailable')
            start = Mock()
            request = {'PATH_INFO': '/oauth/google/status', 'REQUEST_METHOD': 'GET'}
            self.assertEqual(pure.application(request, start), [b'oauth-fixture'])
            google.application.assert_called_once_with(request, start)


if __name__ == '__main__':
    unittest.main()
