"""Offline regressions for dependency identity across certificate renewal."""
from dataclasses import replace
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from nexus_adaptacao import google_integration_runtime as runtime
from nexus_adaptacao import google_read_refresh_pg as pg
from nexus_adaptacao.google_host_read_reader import OperatorReadReaderFactory
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, PostgresOAuthStorage
from nexus_adaptacao.google_read_refresh_memory import ReadRefreshSource
import test_google_host_read_reader as host_fixture

NOW = datetime(2026, 11, 14, tzinfo=timezone.utc)


class FactoryAffinityTests(unittest.TestCase):
    def setUp(self):
        self.host = host_fixture.HostReadTests()
        self.host.setUp()
        self.clock = lambda: NOW
        self.connect = Mock(side_effect=AssertionError('No database access'))
        self.vault = PostgresOAuthStorage(self.connect, EnvelopeCipher(host_fixture.Keys()),
            index_key=b'i' * 32, clock=self.clock, identity_profile_enabled=True)
        self.oauth = SimpleNamespace(enabled=True, identity_profile_enabled=True,
            resolve_operator=self.host.resolve, vault=self.vault, clock=self.clock)
        self.exchange = Mock(side_effect=TimeoutError('synthetic unknown outcome'))
        self.factory = OperatorReadReaderFactory(page_loader=self.host.page,
            exchange=self.exchange, guard=Mock())

    def test_new_vault_or_clock_is_rejected_before_reader_or_provider(self):
        first = self.factory(self.oauth)
        other_vault = PostgresOAuthStorage(self.connect, EnvelopeCipher(host_fixture.Keys()),
            index_key=b'i' * 32, clock=self.clock, identity_profile_enabled=True)
        for changes in ({'vault': other_vault}, {'clock': lambda: NOW},
                        {'vault': other_vault, 'clock': lambda: NOW}):
            with self.subTest(changes=tuple(changes)):
                candidate = SimpleNamespace(**(vars(self.oauth) | changes))
                with self.assertRaisesRegex(PermissionError, 'dependencies changed'):
                    self.factory(candidate)
        self.assertIs(self.factory(self.oauth), first)
        self.connect.assert_not_called()
        self.exchange.assert_not_called()
        self.host.page.assert_not_called()

    def test_mutating_cached_backend_dependencies_is_rejected(self):
        self.factory(self.oauth)
        self.oauth.clock = lambda: NOW
        with self.assertRaises(PermissionError):
            self.factory(self.oauth)
        self.exchange.assert_not_called()

    def test_safe_rebuild_preserves_hold_and_exact_source_and_clock(self):
        old = replace(self.host.credential, expires_at=NOW-timedelta(hours=1),
                      read_envelope_ref='a' * 64)
        source = Mock(return_value=ReadRefreshSource(old, 'r' * 40))
        binding = VerifiedAccountBinding(old.clinic_id, old.calendar_id, old.google_account)
        with patch.object(pg, 'PostgresReadRefreshSource', return_value=source) as constructor:
            first = self.factory(self.oauth)
        constructor.assert_called_once_with(self.vault)
        with self.assertRaises(PermissionError):
            first._refresher.load(binding, authorize=lambda: True)
        second = self.factory(SimpleNamespace(**vars(self.oauth)))
        self.assertIsNot(first, second)
        self.assertIs(second._refresher, first._refresher)
        self.assertIs(second._clock, self.clock)
        self.assertIs(second._refresher._clock, self.clock)
        with self.assertRaises(PermissionError):
            second._refresher.load(binding, authorize=lambda: True)
        self.exchange.assert_called_once()


class RuntimeStorageTests(unittest.TestCase):
    def setUp(self):
        self.env = {key: 'fixture' for key in runtime._REQUIRED}
        self.env.update(NEXUS_GOOGLE_OAUTH_ENABLED='1',
                        NEXUS_GOOGLE_ORIGIN='https://fixture.invalid')
        self.request = {'wsgi.url_scheme': 'https', 'HTTP_HOST': 'fixture.invalid'}
        self.connect = Mock(side_effect=AssertionError('No database access'))
        self.clock = lambda: NOW
        self.dependencies = runtime.StorageDependencies(self.connect,
            EnvelopeCipher(host_fixture.Keys()), b'i' * 32, self.clock)

    def test_storage_vault_identity_and_clock_are_stable_without_io(self):
        one = self.dependencies.oauth_vault()
        self.assertIs(one, self.dependencies.oauth_vault())
        self.assertIs(one._clock, self.clock)
        self.assertIs(one._connect, self.connect)
        self.connect.assert_not_called()

    def test_real_backend_composition_reuses_vault_and_clock_after_cert_renewal(self):
        self.env.update(NEXUS_GOOGLE_CLIENT_ID='fixture.apps.googleusercontent.com',
            NEXUS_GOOGLE_CLIENT_SECRET='synthetic-secret',
            NEXUS_GOOGLE_BINDINGS_JSON=json.dumps([['op', 'clinic', 'calendar', 'subject']]))
        kwargs = dict(now=NOW, certificates={'fixture': 'synthetic-certificate-' * 3},
            certificates_valid_until=NOW+timedelta(minutes=5),
            storage_dependencies=self.dependencies)
        first, _ = runtime.build_runtime(self.env, **kwargs)
        second, _ = runtime.build_runtime(self.env, **kwargs)
        factory = OperatorReadReaderFactory(page_loader=Mock(), exchange=Mock(), guard=Mock())
        one, two = factory(first), factory(second)
        self.assertIsNot(first, second)
        self.assertIs(first.vault, second.vault)
        self.assertIs(first.clock, second.clock)
        self.assertIs(one._refresher, two._refresher)
        self.assertIs(two._refresher._source_loader._vault, second.vault)
        self.assertIs(two._refresher._clock, second.clock)
        self.connect.assert_not_called()

    def test_certificate_rebuild_reuses_storage_but_config_change_does_not(self):
        certs = Mock(side_effect=lambda now: ({}, now+timedelta(minutes=1)))
        with patch.object(runtime, 'build_runtime', return_value=(object(), None)) as builder, \
             patch.object(runtime, 'build_storage_dependencies',
                          return_value=self.dependencies) as storage:
            app = runtime.GoogleIntegrationRuntime(self.env, cert_fetch=certs, builder=builder)
            app.backend(self.request)
            app._expires = NOW-timedelta(days=1)
            app.backend(self.request)
            self.assertEqual(builder.call_count, 2)
            storage.assert_called_once()
            for call in builder.call_args_list:
                self.assertIs(call.kwargs['storage_dependencies'], self.dependencies)
            self.env['NEXUS_GOOGLE_INDEX_KEY_B64'] = 'changed-fixture'
            app.backend(self.request)
            self.assertEqual(storage.call_count, 2)
        self.connect.assert_not_called()

    def test_failed_certificate_rebuild_does_not_replace_storage(self):
        with patch.object(runtime, 'build_runtime', return_value=(object(), None)) as builder, \
             patch.object(runtime, 'build_storage_dependencies',
                          return_value=self.dependencies) as storage:
            app = runtime.GoogleIntegrationRuntime(self.env,
                cert_fetch=lambda now: ({}, now+timedelta(minutes=1)), builder=builder)
            app.backend(self.request)
            app._expires = NOW-timedelta(days=1)
            builder.side_effect = ValueError('synthetic certificate rebuild failure')
            with self.assertRaises(ValueError):
                app.backend(self.request)
            builder.side_effect = None
            app.backend(self.request)
            storage.assert_called_once()
            self.assertIs(builder.call_args.kwargs['storage_dependencies'], self.dependencies)


if __name__ == '__main__':
    unittest.main()
