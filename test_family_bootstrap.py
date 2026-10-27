"""Focal offline construction: real loader/host/adapter, simulated stores/driver.

No PostgreSQL, Google, Meta, real secrets, key provisioning or live OAuth proof.
"""
import base64
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    sys.modules[name] = result
    spec.loader.exec_module(result)
    return result


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        package = ModuleType('nexus_adaptacao')
        package.__path__ = []
        dependencies = {
            'google_oauth_backend_http': ('GoogleOAuthBackend', '_response'),
            'google_oauth_identity': ('GoogleIdentityVerifier',),
            'google_oauth_official_exchange': ('GoogleWebClientSecret',),
            'google_oauth_operator_session': ('GoogleOAuthOperatorSessionResolver',),
            'google_oauth_pg_storage': ('EnvelopeCipher', 'PostgresOAuthStorage'),
            'google_oauth_readonly_preflight': ('GoogleOAuthReadOnlyPreflight',),
            'google_operator_login': ('GoogleOperatorLogin', 'GoogleLoginIdentityVerifier'),
            'google_operator_login_http': ('GoogleOperatorLoginHTTP',),
            'google_operator_login_pg': ('PostgresOperatorLoginStore',),
        }
        supplied = {'nexus_adaptacao': package}
        for name, symbols in dependencies.items():
            child = ModuleType('nexus_adaptacao.' + name)
            for symbol in symbols:
                setattr(child, symbol, Mock(name=symbol))
            supplied[child.__name__] = child
        driver = ModuleType('psycopg')
        driver.connect = Mock(side_effect=AssertionError('No DB'))
        supplied['psycopg'] = driver
        # Adapter's runtime type/exception are replaced, not its routing logic.
        runtime = ModuleType('family_runtime')
        runtime.FamilyRuntime = type('FamilyRuntime', (), {})
        supplied['family_runtime'] = runtime
        pilot = ModuleType('nexus_adaptacao.family_pilot_pg')
        pilot.NotPilotMessage = type('NotPilotMessage', (Exception,), {})
        supplied[pilot.__name__] = pilot
        self.modules = patch.dict(sys.modules, supplied)
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.environ = patch('os.environ', {})
        self.environ.start()
        self.addCleanup(self.environ.stop)
        self.network = patch('socket.create_connection', side_effect=AssertionError('No network'))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.driver = driver
        self.oauth = module('nexus_adaptacao.google_integration_runtime',
            ROOT/'nexus_integrado/nexus_adaptacao/google_integration_runtime.py')
        module('family_host', ROOT/'family_host.py')
        module('family_runtime_wsgi', ROOT/'family_runtime_wsgi.py')
        self.launcher = module('family_launcher', ROOT/'family_launcher.py')
        self.bootstrap = module('family_bootstrap', ROOT/'family_bootstrap.py')
        self.env = {
            'NEXUS_META_POSTGRES_DSN': 'postgresql://fixture@fixture.invalid/test?sslmode=require',
            'NEXUS_GOOGLE_ENCRYPTION_KEY_B64': base64.b64encode(b'e'*32).decode(),
            'NEXUS_GOOGLE_INDEX_KEY_B64': base64.b64encode(b'i'*32).decode(),
            'NEXUS_META_APP_SECRET': 'a'*32,
            'NEXUS_META_CLINIC_PHONE_IDS_JSON': '{"clinic":"12345678901"}',
            'NEXUS_META_EVENT_DIGEST_KEY': 'd'*32,
            'NEXUS_META_TEST_PHONE_NUMBER_ID': '12345678901',
        }
        scope = dict(sponsor_operator_id='operator', clinic_id='clinic', calendar_id='calendar',
                     google_account='account', service_id='service', professional_id='professional',
                     unit_id='unit', credential_ref='read-reference')
        self.config = dict(routing_revision='fixture-v1', read_scope=scope,
            write_scope=dict(scope, credential_ref='write-reference'),
            pins=dict(expected_source_ref='source', expected_revision=1, expected_config_digest='a'*64),
            offer_ttl_seconds=300, max_age_seconds=120)

    def test_explicit_loader_closed_startup_and_strict_configuration(self):
        with patch('builtins.open', side_effect=AssertionError('Disabled file read')):
            app = self.bootstrap.create_application('/not-read', environment=Mock())
        statuses = []
        self.assertEqual(app({}, lambda s,h:statuses.append(s)), [b'family_host_disabled'])
        self.assertEqual(statuses, ['503 Service Unavailable'])
        self.driver.connect.assert_not_called()
        self.launcher = module('family_launcher', ROOT/'family_launcher.py')
        with self.assertRaisesRegex(ValueError, 'legacy WSGI'):
            self.bootstrap.create_application('/not-read', enabled=True, environment=self.env,
                                              legacy_application=object())
        typed = self.bootstrap.FamilyHostConfiguration.from_mapping(self.config)
        assembled = self.bootstrap.load_bootstrap(self.env, typed)
        self.assertEqual(assembled['read_scope']['credential_ref'], 'read-reference')
        self.assertEqual(assembled['write_scope']['credential_ref'], 'write-reference')
        self.assertEqual(assembled['ingest_options']['dsn'], self.env['NEXUS_META_POSTGRES_DSN'])
        self.assertEqual(assembled['app_secret'], b'a'*32)
        self.assertEqual(assembled['ingest_options']['digest_key'], b'd'*32)
        self.assertNotIn('sender_environment', assembled)
        for query in ('', '?sslmode=disable', '?sslmode=require&sslmode=require'):
            bad = dict(self.env, NEXUS_META_POSTGRES_DSN='postgresql://fixture.invalid/test'+query)
            with self.subTest(query=query), self.assertRaises(ValueError):
                self.bootstrap.load_bootstrap(bad, typed)
        with self.assertRaises(ValueError):self.bootstrap.load_bootstrap({}, typed)
        for addition in ({'enabled': True}, {'dsn': 'not-allowed'}, {'tokens': 'not-allowed'}):
            with self.subTest(field=next(iter(addition))), self.assertRaises(ValueError):
                self.bootstrap.FamilyHostConfiguration.from_mapping(dict(self.config, **addition))
        wrong = dict(self.config, write_scope=dict(self.config['write_scope'], calendar_id='other'))
        with self.assertRaises(ValueError):self.bootstrap.FamilyHostConfiguration.from_mapping(wrong)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'administrative.json'
            path.write_text('{"routing_revision":"a","routing_revision":"b"}')
            with self.assertRaises(ValueError):self.bootstrap.load_configuration(str(path))
            path.write_text(' '*65537)
            with self.assertRaises(ValueError):self.bootstrap.load_configuration(str(path))
            path.write_text(json.dumps(self.config))
            legacy = Mock(return_value=[b'original-get-verification'])
            app = self.bootstrap.create_application(str(path), enabled=True,
                legacy_application=legacy, environment=self.env)
            request = {'PATH_INFO':'/webhooks/whatsapp', 'REQUEST_METHOD':'GET'}
            response = Mock()
            self.assertEqual(app(request,response), [b'original-get-verification'])
            legacy.assert_called_once_with(request,response)
        with self.assertRaisesRegex(PermissionError, 'WRITE'):
            self.launcher.run_once(event_digest='a'*64, send=False)
        self.driver.connect.assert_not_called()

    def test_oauth_dependency_extraction_preserves_composition_without_io(self):
        env = dict(self.env, NEXUS_GOOGLE_OAUTH_ENABLED='1',
            NEXUS_GOOGLE_CLIENT_ID='fixture-client', NEXUS_GOOGLE_CLIENT_SECRET='fixture-secret',
            NEXUS_GOOGLE_ORIGIN='https://fixture.invalid',
            NEXUS_GOOGLE_BINDINGS_JSON='[["operator","clinic","calendar","subject"]]')
        connect = Mock(side_effect=AssertionError('No DB'))
        now = datetime(2026, 10, 27, tzinfo=timezone.utc)
        result = self.oauth.build_runtime(env, now=now, certificates={},
            certificates_valid_until=now, connect=connect, flow_factory=Mock())
        self.assertEqual(result, (self.oauth.GoogleOAuthBackend.return_value,
                                  self.oauth.GoogleOperatorLoginHTTP.return_value))
        first = self.oauth.PostgresOperatorLoginStore.call_args
        second = self.oauth.PostgresOAuthStorage.call_args
        self.assertIs(first.args[0], connect)
        self.assertIs(second.args[0], connect)
        self.assertIs(first.args[1], second.args[1])
        self.assertEqual(first.kwargs['index_key'], b'i'*32)
        self.assertEqual(first.kwargs['index_key'], second.kwargs['index_key'])
        self.assertTrue(second.kwargs['identity_profile_enabled'])
        self.assertEqual(self.oauth.GoogleWebClientSecret.call_args_list[0].args,
                         ('fixture-client','fixture-secret','https://fixture.invalid/oauth/google/callback'))
        for invalid in ({'NEXUS_GOOGLE_ORIGIN':'http://fixture.invalid'},
                        {'NEXUS_GOOGLE_BINDINGS_JSON':'[]'},
                        {'NEXUS_GOOGLE_INDEX_KEY_B64':env['NEXUS_GOOGLE_ENCRYPTION_KEY_B64']}):
            with self.subTest(field=next(iter(invalid))), self.assertRaises(ValueError):
                self.oauth.build_runtime(dict(env,**invalid),now=now,certificates={},
                    certificates_valid_until=now,connect=connect)
        dependency = self.oauth.build_storage_dependencies(self.env)
        self.assertEqual(repr(dependency), 'StorageDependencies(<redacted>)')
        self.driver.connect.assert_not_called()
        # Invoke only the injected fake driver to inspect unchanged connection options.
        with self.assertRaisesRegex(AssertionError, 'No DB'):dependency.connect()
        self.driver.connect.assert_called_once_with(self.env['NEXUS_META_POSTGRES_DSN'],
            sslmode='require',connect_timeout=5,
            options='-c statement_timeout=5000 -c lock_timeout=2000',autocommit=False)
        connect.assert_not_called()


if __name__ == '__main__':
    unittest.main()
