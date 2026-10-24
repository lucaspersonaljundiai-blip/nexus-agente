"""Prepared factory, real adapter classes, synthetic repository/provider values.

No DB, process or network. PR64/65 supplied only by explicit byte-pinned fixture.
"""
import base64
from dataclasses import replace
import json
import os
import sys
import unittest
from unittest.mock import Mock, patch

from nexus_adaptacao.google_create_runtime import build_google_create_booking
from nexus_adaptacao.google_calendar_process_transport import GoogleCalendarProcessTransport
from nexus_adaptacao.google_oauth_pg_storage import PostgresOAuthStorage
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_calendar_read_policy_pg import PostgresCalendarReadPolicyRepository
from nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository, CurrentWritePolicy
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault, StoredWriteCredentialSnapshot
from nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
from nexus_adaptacao.google_operator_schedule_source import DurableAgendaScheduleSource
from nexus_adaptacao.google_create_booking import CreateUnavailable
from tests import test_google_create_booking as create_fixture


class FactoryGateTests(unittest.TestCase):
    def test_three_gates_before_dependencies_or_construction(self):
        source, owner, transport = Mock(), Mock(), Mock()
        for enabled, create, read in ((False, '1', '1'), (1, '1', '1'),
                                     (True, '0', '1'), (True, '1', '0')):
            env = {'NEXUS_GOOGLE_CALENDAR_CREATE_ENABLED': create,
                   'NEXUS_GOOGLE_CALENDAR_READ_ENABLED': read}
            with patch('nexus_adaptacao.google_integration_runtime.build_calendar_reader') as build:
                with self.assertRaisesRegex(ValueError, '^Prepared CREATE configuration unavailable$'):
                    build_google_create_booking(env, enabled=enabled, schedule_source=source,
                                                owner=owner, transports={'x': transport})
                build.assert_not_called()
        source.assert_not_called()
        owner.claim_confirmed.assert_not_called()
        transport.assert_not_called()

    def test_missing_pr_module_before_read_factory(self):
        env = {'NEXUS_GOOGLE_CALENDAR_CREATE_ENABLED': '1',
               'NEXUS_GOOGLE_CALENDAR_READ_ENABLED': '1'}
        with patch.dict(sys.modules, {'nexus_adaptacao.calendar_write_candidate': None}), patch(
                'nexus_adaptacao.google_integration_runtime.build_calendar_reader') as build:
            with self.assertRaisesRegex(ValueError, '^Prepared CREATE configuration unavailable$'):
                build_google_create_booking(env, enabled=True, schedule_source=Mock(),
                                            owner=Mock(), transports={})
            build.assert_not_called()


@unittest.skipUnless(os.environ.get('NEXUS_CREATE_DEPENDENCY_FIXTURE'),
                     'Explicit byte-pinned PR64/65 fixture required')
class CreateFactoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        create_fixture.CreateCompositionTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        create_fixture.CreateCompositionTests.tearDownClass()

    def setUp(self):
        self.c = create_fixture.CreateCompositionTests()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.f = self.c.f.fixture
        self.connect = Mock(side_effect=AssertionError('No DB permitted'))
        self.env = {'NEXUS_GOOGLE_CALENDAR_CREATE_ENABLED': '1',
            'NEXUS_GOOGLE_CALENDAR_READ_ENABLED': '1',
            'NEXUS_GOOGLE_CREATE_SCHEDULE_SOURCE': 'host_repository',
            'NEXUS_GOOGLE_ORIGIN': 'https://nexus.example.invalid',
            'NEXUS_GOOGLE_BINDINGS_JSON': json.dumps([['operator', 'clinic',
                self.f.context.calendar_id, 'synthetic-subject']]),
            'NEXUS_GOOGLE_ENCRYPTION_KEY_B64': base64.b64encode(b'e' * 32).decode(),
            'NEXUS_GOOGLE_INDEX_KEY_B64': base64.b64encode(b'i' * 32).decode(),
            'NEXUS_META_POSTGRES_DSN': 'postgresql://synthetic.invalid/unreachable'}
        self.write_policy = CurrentWritePolicy('operator', 'clinic', self.f.context.calendar_id,
            'synthetic-subject', 'pro', 'unit', 'write-policy', 'explicit-consent', 'a' * 64,
            1, self.c.authorization.valid_until, False, True, True, False, False)
        self.write_credential = StoredWriteCredentialSnapshot('operator', 'clinic',
            self.f.context.calendar_id, 'synthetic-subject', 'a' * 64,
            self.c.grant.token, self.c.grant.expires_at, WRITE_SCOPES)
        self.write_reads = []
        def current_write_policy(_, context, **scope):
            self.write_reads.append(('policy', context, scope))
            return self.write_policy
        def current_write_credential(_, context):
            self.write_reads.append(('vault', context))
            return self.write_credential
        # Real bound methods preserve the reviewed factory's __self__ contract.
        replacements = ((PostgresOperatorLoginStore, 'load_session_by_digest',
                         lambda _, digest: self.f.sessions(digest)),
                        (PostgresOAuthStorage, 'load_read_credential',
                         lambda _, context: self.f.vault(context)),
                        (PostgresCalendarReadPolicyRepository, 'load_read_policy',
                         lambda _, context: self.f.policies(context)),
                        (PostgresWritePolicyRepository, 'load_policy', current_write_policy),
                        (PostgresWriteCredentialVault, 'load_access_snapshot', current_write_credential),
                        (GoogleCalendarProcessTransport, '__call__',
                         lambda _, request: self.c.provider(request)))
        for cls, name, method in replacements:
            p = patch.object(cls, name, method)
            p.start()
            self.addCleanup(p.stop)
        p = patch('subprocess.Popen', side_effect=AssertionError('No child permitted'))
        self.spawn = p.start()
        self.addCleanup(p.stop)
        self.process_transport = GoogleCalendarProcessTransport(
            allowed_calendar_id=self.f.context.calendar_id,
            enabled=True, host_process_execution_accepted=True)
        self.transports = {self.f.context.calendar_id: self.process_transport}

    def build(self, **overrides):
        values = dict(enabled=True, schedule_source=self.c.f.schedules,
            owner=self.c.owner, transports=self.transports, connect=self.connect,
            page_loader=self.f.pages, clock=self.f.clock)
        values.update(overrides)
        return build_google_create_booking(self.env, **values)

    def test_prepared_real_adapters_no_constructor_io_and_shared_resolver(self):
        core = self.build()
        self.assertIs(core._resolve, core._availability._resolve)
        self.assertIs(core._resolve, core._availability._reader._resolve)
        read_store = core._availability._reader._credential.__self__
        self.assertIs(type(read_store), PostgresOAuthStorage)
        self.assertIs(read_store._connect, self.connect)
        self.assertEqual(read_store._index_key, b'i' * 32)
        self.connect.assert_not_called()
        self.spawn.assert_not_called()
        self.f.clock.assert_not_called()
        self.f.sessions.assert_not_called()
        self.f.pages.assert_not_called()
        self.c.f.schedules.assert_not_called()
        self.assertFalse(self.write_reads)
        self.assertFalse(self.c.events)

    def test_end_to_end_synthetic_factory_composes_existing_candidate_and_verifier(self):
        core = self.build()
        result = core.create(self.f.env, self.c.command)
        self.assertEqual(result.state, 'applied')
        self.assertEqual(self.c.events.count('POST'), 1)
        self.assertIn('availability', self.c.events)
        self.assertGreaterEqual(len(self.write_reads), 3)
        self.assertEqual(core.create(self.f.env, self.c.command).state, 'conflict')
        self.assertEqual(self.c.events.count('POST'), 1)
        self.connect.assert_not_called()
        self.spawn.assert_not_called()

    def test_outside_snapshot_binding_denied_before_write_policy_or_claim(self):
        self.env['NEXUS_GOOGLE_BINDINGS_JSON'] = json.dumps([['other-operator', 'clinic',
            self.f.context.calendar_id, 'synthetic-subject']])
        core = self.build()
        with self.assertRaises(CreateUnavailable):
            core.create(self.f.env, self.c.command)
        self.assertFalse(self.write_reads)
        self.assertFalse(self.c.events)
        self.f.pages.assert_not_called()

    def test_environment_and_transport_mapping_are_snapshots_not_ambient_mutations(self):
        core = self.build()
        self.env.clear()
        self.transports.clear()
        self.assertEqual(core.create(self.f.env, self.c.command).state, 'applied')
        self.assertEqual(self.c.events.count('POST'), 1)

    def test_current_db_policy_revocation_still_applies_after_build(self):
        core = self.build()
        self.write_policy = replace(self.write_policy, revoked=True)
        with self.assertRaises(CreateUnavailable):
            core.create(self.f.env, self.c.command)
        self.assertFalse(self.c.events)
        self.f.pages.assert_not_called()

    def test_missing_or_non_exact_owner_and_schedule_source_rejected(self):
        for changes in ({'owner': object()}, {'schedule_source': None},
                        {'owner': type('BookingOnly', (), {'claim': lambda *_: True,
                                                         'finalize': lambda *_: True})()}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.build(**changes)
        self.connect.assert_not_called()
        self.f.clock.assert_not_called()

    def test_transport_mapping_requires_exact_enabled_calendar_instances(self):
        disabled = GoogleCalendarProcessTransport(allowed_calendar_id=self.f.context.calendar_id)
        foreign = GoogleCalendarProcessTransport(allowed_calendar_id='foreign',
            enabled=True, host_process_execution_accepted=True)
        for transports in ({}, {self.f.context.calendar_id: Mock()},
                           {self.f.context.calendar_id: disabled},
                           {self.f.context.calendar_id: foreign},
                           self.transports | {'foreign': foreign}):
            with self.subTest(transports=transports), self.assertRaises(ValueError):
                self.build(transports=transports)
        self.connect.assert_not_called()
        self.spawn.assert_not_called()

    def test_local_pilot_source_requires_exact_explicit_opt_in(self):
        source = DurableAgendaScheduleSource(connect=Mock(),
            mappings={('clinic', self.f.context.calendar_id): self.f.policy.scope},
            request_resolver=Mock(), clock=self.f.clock, enabled=True)
        with self.assertRaises(ValueError):
            self.build(schedule_source=source)
        self.env['NEXUS_GOOGLE_CREATE_SCHEDULE_SOURCE'] = 'local_pilot_sqlite'
        core = self.build(schedule_source=source)
        self.assertIs(core._availability._schedule, source)
        source._connect.assert_not_called()
        source._request.assert_not_called()
        with self.assertRaises(ValueError):
            self.build()  # ordinary callback cannot impersonate the pilot source

    def test_internal_read_factory_contract_drift_fails_closed(self):
        from nexus_adaptacao.google_integration_runtime import build_calendar_reader
        reader = build_calendar_reader(self.env, enabled=True, connect=self.connect,
                                       page_loader=self.f.pages, clock=self.f.clock)
        reader._credential = lambda _: None  # no real bound vault custody
        with patch('nexus_adaptacao.google_integration_runtime.build_calendar_reader', return_value=reader):
            with self.assertRaisesRegex(ValueError, '^Prepared CREATE configuration unavailable$'):
                self.build()
        self.connect.assert_not_called()
        self.assertFalse(self.c.events)
