"""Real ingress/request/selection/delegation/config repositories; simulated DBAPI."""
from datetime import timedelta
from dataclasses import replace
import unittest

from tests import test_meta_pilot_self_request_pg as requests_fixture
from tests import test_meta_pilot_service_selection_pg as selections_fixture
from tests import test_google_approved_service_config_pg as config_fixture
from nexus_adaptacao.meta_pilot_service_selection_pg import PostgresFictionalServiceSelectionStore
from nexus_adaptacao import google_service_delegation_pg as delegation
from nexus_adaptacao import google_service_approved_config_pg as config
from nexus_adaptacao.google_service_request_policy import (
    GoogleServiceRequestPolicyReader, ServiceRequestPolicyRoute, ConfiguredServiceUnavailable)


class DB(selections_fixture.DB):
    def __init__(self, clock, policy):
        super().__init__()
        self.clock, self.policy = clock, policy
        self.grants = {}
        self.principal = ('service','service','scram-sha-256:service',42,'nexus',1234,'service',True,*([False]*13))
        self.principal_hook = lambda: None
        self.policy_hook = lambda: None
        self.policy_reads = 0
    def connect(self):
        self.connections += 1
        return Connection(self)


class Connection(selections_fixture.Connection):
    def cursor(self): return Cursor(self)


class Cursor(selections_fixture.Cursor):
    def execute(self, sql, params=()):
        db = self.connection.db
        if sql in ('SELECT clock_timestamp()', 'SELECT pg_catalog.clock_timestamp()'):
            db.calls.append(sql)
            self.row = (db.clock(),)
        elif sql == delegation._PRINCIPAL_SQL:
            db.calls.append(sql)
            db.principal_hook()
            self.row = db.principal
        elif sql.startswith('SELECT revision,valid_from'):
            db.calls.append(sql)
            self.row = db.grants.get(params[0])
        elif sql == config._ACL_SQL:
            db.calls.append(sql)
            self.row = (False,) * 8
        elif sql == config._POLICY_SQL:
            db.calls.append(sql)
            db.policy_reads += 1
            db.policy_hook()
            self.row = db.policy
        else: super().execute(sql, params)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.human = config_fixture.ApprovedConfigTests()
        self.human.setUp()
        self.approved = self.human.approve()
        head, r = self.human.db.head, self.human.db.revisions[1]
        policy = (head['source'], head['revoked'], head['revoke_ref'], r[1], r[3],
                  r[4], r[5], r[6], r[7], *r[8:])
        self.now = config_fixture.NOW
        self.clock = lambda: self.now
        self.db = DB(self.clock, policy)
        self.connect = self.db.connect
        self.fixture = requests_fixture.RequestTests()
        self.fixture.setUp()
        self.fixture.source.db = self.fixture.db = self.db
        self.fixture.ingress = self.fixture.source.service(connect=self.connect,
            cipher=self.human.fixture.store._cipher, clock=self.clock)
        self.requests = self.fixture.store()
        self.request = self.requests.start(*self.fixture.signed())
        self.selections = PostgresFictionalServiceSelectionStore(
            requests=self.requests, enabled=True, fictional_pilot=True)
        self.delegation = delegation.PostgresDatabaseServiceDelegationReader(
            connect=self.connect, cipher=self.fixture.ingress._store._cipher, index_key=b'i'*32,
            clock=self.clock, enabled=True)
        self.scope = dict(sponsor_operator_id='sponsor', clinic_id='clinic', calendar_id='calendar@example.invalid',
            google_account='verified-subject', service_id='service', professional_id='professional',
            unit_id='unit', credential_ref='a'*64, purpose='calendar_read')
        self.binding = dict(database_oid=42,database_name='nexus',role_oid=1234,role_name='service') | self.scope
        self.locator = self.delegation._store._index(delegation._PURPOSE, self.binding)
        self.db.grants[self.locator] = (1,self.now-timedelta(minutes=1),self.now+timedelta(hours=1),True,False,
            *self.delegation._store._seal(delegation._PURPOSE,self.locator,self.binding|{'grant_ref':'grant'}))
        self.config = config.GoogleServiceApprovedConfigReader(delegation_reader=self.delegation, enabled=True)
        self.routing = {('clinic','service'): ServiceRequestPolicyRoute(
            'sponsor','calendar@example.invalid','verified-subject','professional','unit','a'*64)}
    def bridge(self, **changes):
        return GoogleServiceRequestPolicyReader(**(dict(selections=self.selections,
            configurations=self.config, routing=self.routing, enabled=True) | changes))
    def signed(self, service='service', message_id='wamid.synthetic-selection'):
        payload = self.fixture.payload()
        message = self.fixture.source.message(payload)
        message['id'] = message_id
        message['text']['body'] = f'NEXUS TESTE SERVICO {service} PEDIDO {self.request.request_ref}'
        return self.fixture.source.signed(payload)

    def test_actual_custody_current_selection_and_policy_not_clinical_eligibility(self):
        result = self.bridge().resolve(*self.signed())
        self.assertEqual(result.request_ref, self.request.request_ref)
        self.assertEqual(result.patient_ref, self.request.patient_ref)
        self.assertEqual(result.approved_config, self.approved)
        self.assertTrue(result.configured_service)
        self.assertFalse(result.clinical_eligibility_established)
        self.assertFalse(result.availability_checked)
        self.assertFalse(result.booking_performed)
        self.assertEqual(result.patient_state, 'unverified_prospective')
        self.assertNotIn(self.request.patient_ref, repr(result))
        self.assertFalse(hasattr(result, 'options'))

    def test_revalidation_reads_only_and_expected_snapshot_never_authority(self):
        bridge = self.bridge()
        snapshot = bridge.resolve(*self.signed())
        self.db.calls.clear()
        current = bridge.revalidate(*self.signed(), expected=snapshot)
        self.assertEqual(current, snapshot)
        self.assertTrue(all(sql.startswith(('SELECT', 'SHOW')) for sql in self.db.calls))
        with self.assertRaises(ConfiguredServiceUnavailable):
            bridge.revalidate(*self.signed(), expected=replace(snapshot, patient_ref='invented'))
        self.requests._enabled = False
        before = self.db.connections
        with self.assertRaises(ConfiguredServiceUnavailable):
            bridge.revalidate(*self.signed(), expected=snapshot)
        self.assertEqual(before, self.db.connections)

    def test_disabled_and_different_custody_fail_before_io(self):
        before = self.db.connections
        with self.assertRaises(ConfiguredServiceUnavailable): self.bridge(enabled=False).resolve(*self.signed())
        self.assertEqual(self.db.connections, before)
        original = self.config._store._connect
        self.config._store._connect = lambda: self.db.connect()
        with self.assertRaises(ValueError): self.bridge()
        self.config._store._connect = original

    def test_unmapped_service_or_missing_delegation_retains_only_selection(self):
        with self.assertRaises(ConfiguredServiceUnavailable): self.bridge().resolve(*self.signed('not-configured'))
        self.assertEqual(len(self.db.selections), 1)
        self.assertEqual(self.db.policy_reads, 0)
        self.db.grants.clear()
        with self.assertRaises(ConfiguredServiceUnavailable): self.bridge().resolve(*self.signed(message_id='wamid.synthetic-second'))
        self.assertEqual(len(self.db.selections), 2)
        self.assertEqual(self.db.policy_reads, 0)

    def test_old_replay_and_selection_changed_during_policy_read_rejected(self):
        self.selections.select(*self.signed())
        self.selections.select(*self.signed(message_id='wamid.synthetic-second'))
        with self.assertRaises(ConfiguredServiceUnavailable): self.bridge().resolve(*self.signed())
        self.setUp()
        def change():
            if self.db.policy_reads == 1:
                self.selections.select(*self.signed(message_id='wamid.synthetic-new-current'))
        self.db.policy_hook = change
        with self.assertRaises(ConfiguredServiceUnavailable): self.bridge().resolve(*self.signed())
        self.assertEqual(len(self.db.selections), 2)

    def test_same_factory_different_actual_principal_and_changed_grant_rejected(self):
        # Initial delegation read checks principal three times. The next read
        # is the independently opened request/selection connection.
        count = 0
        def switch():
            nonlocal count
            count += 1
            if count == 4:
                row = list(self.db.principal)
                row[5] = 9999
                self.db.principal = tuple(row)
        self.db.principal_hook = switch
        with self.assertRaises(ConfiguredServiceUnavailable): self.bridge().resolve(*self.signed())
        self.assertEqual(self.db.policy_reads, 0)
        self.setUp()
        def revoke():
            if self.db.policy_reads == 2:
                row = list(self.db.grants[self.locator])
                row[4] = True
                self.db.grants[self.locator] = tuple(row)
        self.db.policy_hook = revoke
        with self.assertRaises(ConfiguredServiceUnavailable): self.bridge().resolve(*self.signed())

    def test_policy_revocation_rejected_no_false_configured_snapshot(self):
        row = list(self.db.policy)
        row[1:3] = [self.now, 'revoked']
        self.db.policy = tuple(row)
        with self.assertRaisesRegex(ConfiguredServiceUnavailable, '^Current configured fictional service unavailable$'):
            self.bridge().resolve(*self.signed())
        self.assertEqual(len(self.db.selections), 1)


if __name__ == '__main__': unittest.main()
