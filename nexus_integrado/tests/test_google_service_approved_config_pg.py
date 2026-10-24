"""Actual human custody writer + service delegation/cipher; simulated PG only."""
from datetime import timedelta
import unittest

from tests import test_google_approved_service_config_pg as config_fixture
from tests import test_google_service_delegation_pg as delegation_fixture
from nexus_adaptacao import google_service_delegation_pg as delegation
from nexus_adaptacao import google_service_approved_config_pg as m


class DB(delegation_fixture.DB):
    def __init__(self, clock, row):
        super().__init__(clock)
        self.policy_row = row
        self.policy_reads = 0
        self.policy_hook = lambda: None
        self.acl = (False,) * 8
    def connect(self):
        self.connections += 1
        return Connection(self)


class Connection(delegation_fixture.Connection):
    def execute(self, sql, params=()):
        if sql == m._ACL_SQL:
            self.db.calls.append((sql, params))
            self.row = self.db.acl
        elif sql == m._POLICY_SQL:
            self.db.calls.append((sql, params))
            self.db.policy_reads += 1
            self.db.policy_hook()
            self.row = self.db.policy_row
        else: super().execute(sql, params)


class ServiceConfigTests(unittest.TestCase):
    def setUp(self):
        self.human = config_fixture.ApprovedConfigTests()
        self.human.setUp()
        self.approved = self.human.approve()
        head, r = self.human.db.head, self.human.db.revisions[1]
        row = (head['source'], head['revoked'], head['revoke_ref'], r[1], r[3],
               r[4], r[5], r[6], r[7], *r[8:])
        self.now = config_fixture.NOW
        self.db = DB(lambda: self.now, row)
        self.reader = delegation.PostgresDatabaseServiceDelegationReader(
            connect=self.db.connect, cipher=self.human.fixture.store._cipher,
            index_key=self.human.fixture.store._index_key, clock=lambda: self.now, enabled=True)
        self.scope = dict(sponsor_operator_id='distinct-sponsor', clinic_id='clinic',
            calendar_id='calendar@example.invalid', google_account='verified-subject',
            service_id='service', professional_id='professional', unit_id='unit', credential_ref='a'*64)
        self.binding = dict(database_oid=42, database_name='nexus', role_oid=1234, role_name='service',
                            **self.scope, purpose='calendar_read')
        self.locator = self.reader._store._index(delegation._PURPOSE, self.binding)
        self.grant()
        self.service = m.GoogleServiceApprovedConfigReader(delegation_reader=self.reader, enabled=True)
    def grant(self):
        self.db.rows[self.locator] = (7, self.now-timedelta(minutes=1), self.now+timedelta(hours=1),
            True, False, *self.reader._store._seal(delegation._PURPOSE, self.locator,
                                                  self.binding | {'grant_ref':'read-delegation'}))
    def discover(self, **changes): return self.service.discover_current(**(self.scope | changes))
    def pinned(self, **changes):
        pins = dict(expected_source_ref=self.approved.source_ref, expected_revision=self.approved.revision,
                    expected_config_digest=self.approved.config_digest)
        return self.service.load_pinned(**(self.scope | pins | changes))

    def test_discover_then_exact_pins_and_historical_admin_expiry_independent(self):
        self.assertEqual(self.discover(), self.approved)
        self.assertEqual(self.pinned(), self.approved)
        # Original administrator grant AND session expire, policy remains valid;
        # current service delegation has its own sponsor and validity.
        self.now += timedelta(minutes=31)
        self.grant()
        self.assertEqual(self.pinned(), self.approved)
        self.assertEqual(self.approved.approver_ref, 'operator')
        self.assertNotEqual(self.scope['sponsor_operator_id'], self.approved.approver_ref)
        self.assertTrue(all(sql.startswith(('SELECT', 'SHOW')) for sql, _ in self.db.calls))
        self.assertFalse(any('FOR SHARE' in sql for sql, _ in self.db.calls))

    def test_default_off_invalid_partial_pins_no_authority_substitution(self):
        self.service._enabled = False
        with self.assertRaises(m.ServiceApprovedConfigUnavailable): self.discover()
        self.assertEqual(self.db.connections, 0)
        self.service._enabled = True
        for changes in ({'expected_source_ref':None}, {'expected_revision':None},
                        {'expected_revision':True}, {'expected_config_digest':None}):
            with self.assertRaises(m.ServiceApprovedConfigUnavailable): self.pinned(**changes)
        self.assertEqual(self.db.connections, 0)
        for changes in ({'expected_source_ref':'other'}, {'expected_revision':2},
                        {'expected_config_digest':'0'*64}, {'clinic_id':'foreign'},
                        {'sponsor_operator_id':'other'}, {'credential_ref':'b'*64}):
            with self.assertRaises(m.ServiceApprovedConfigUnavailable): self.pinned(**changes)

    def test_config_ownership_and_all_mutation_flags_rejected(self):
        for index in range(8):
            flags = [False] * 8
            flags[index] = True
            self.db.acl = tuple(flags)
            with self.subTest(index=index), self.assertRaises(m.ServiceApprovedConfigUnavailable): self.discover()
        self.assertEqual(self.db.policy_reads, 0)
        self.db.acl = (False,) * 7 + (None,)
        with self.assertRaises(m.ServiceApprovedConfigUnavailable): self.discover()

    def test_revoked_future_expired_corrupt_policy_and_approval_metadata_rejected(self):
        original = self.db.policy_row
        for pos, value in ((1, self.now), (2, 'revocation'), (4, b'wrong-digest'),
                           (7, self.now+timedelta(seconds=1)), (11, b'corrupt-ciphertext')):
            row = list(original)
            row[pos] = value
            self.db.policy_row = tuple(row)
            with self.subTest(pos=pos), self.assertRaises(m.ServiceApprovedConfigUnavailable): self.discover()
        self.db.policy_row = original
        self.now = self.approved.content.valid_until
        self.grant()
        with self.assertRaises(m.ServiceApprovedConfigUnavailable): self.discover()
        self.now = config_fixture.NOW-timedelta(seconds=1)
        self.grant()
        with self.assertRaises(m.ServiceApprovedConfigUnavailable): self.discover()

    def test_policy_or_delegation_change_during_read_rejected(self):
        def change_head():
            if self.db.policy_reads == 2:
                row = list(self.db.policy_row)
                row[1] = self.now
                self.db.policy_row = tuple(row)
        self.db.policy_hook = change_head
        with self.assertRaises(m.ServiceApprovedConfigUnavailable): self.discover()
        self.setUp()
        def change_grant():
            if self.db.grant_reads == 4:
                row = list(self.db.rows[self.locator])
                row[0] += 1
                self.db.rows[self.locator] = tuple(row)
        self.db.grant_hook = change_grant
        with self.assertRaises(m.ServiceApprovedConfigUnavailable): self.discover()

    def test_final_expiry_unknown_commit_and_changed_connection_principal_rejected(self):
        def expire():
            if self.db.policy_reads == 2:
                self.now += timedelta(hours=2)
        self.db.policy_hook = expire
        with self.assertRaises(m.ServiceApprovedConfigUnavailable): self.discover()
        self.setUp()
        self.db.lose_commit = True
        with self.assertRaises(m.ServiceApprovedConfigUnavailable): self.discover()
        self.setUp()
        def switch():
            if self.db.role_reads == 4:
                row = list(self.db.principal)
                row[5] = 9999
                self.db.principal = tuple(row)
        self.db.role_hook = switch
        with self.assertRaises(m.ServiceApprovedConfigUnavailable): self.discover()


if __name__ == '__main__': unittest.main()
