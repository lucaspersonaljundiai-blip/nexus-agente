"""Actual custody/session/AES code over DBAPI simulation, NOT PostgreSQL proof."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import unittest

from nexus_adaptacao.google_approved_service_config_pg import (
    GoogleApprovedServiceConfigStore, ServiceConfigContent, ApprovedServiceConfigUnavailable)
from tests import test_google_service_config_admin_pg as role_fixture
RoleCursor = role_fixture.Cursor
NOW = role_fixture.NOW


class ConfigConnection:
    autocommit = False
    def __init__(self, db):
        self.db = db
        self.head = deepcopy(db.head)
        self.revisions = deepcopy(db.revisions)
        self.dirty = False
    def cursor(self): return ConfigCursor(self)
    def commit(self):
        if self.dirty:
            self.db.head, self.db.revisions = self.head, self.revisions
            self.db.approval_commits += 1
            if self.db.lose_commit_ack:
                raise TimeoutError('synthetic lost approval ACK')
    def rollback(self): self.db.rollbacks += 1
    def close(self): pass


class ConfigCursor(RoleCursor):
    def __init__(self, connection):
        super().__init__(connection.db)
        self.connection = connection
    def execute(self, sql, params=()):
        db, conn = self.db, self.connection
        if 'nexus_approved_service_config_v1' not in sql:
            return super().execute(sql, params)
        db.calls.append((sql, params))
        if 'SELECT nextval' in sql:
            db.sequence += 1
            self.row = (db.sequence,)
        elif sql.startswith('SELECT source_ref,revision'):
            self.row = ((conn.head['source'], conn.head['revision'], conn.head['revoked'],
                             conn.head['revoke_ref']) if conn.head else None)
        elif sql.startswith('INSERT INTO nexus_approved_service_config_v1.revisions'):
            conn.revisions[params[1]] = params
            conn.dirty = True
            self.row = None
        elif sql.startswith('INSERT INTO nexus_approved_service_config_v1.heads'):
            conn.head = dict(binding=params[0], source=params[1], revision=params[2], revoked=None, revoke_ref=None)
            conn.dirty = True
            self.row = None if db.fail_head_cas else (params[2],)
        elif sql.startswith('UPDATE nexus_approved_service_config_v1.heads'):
            if (conn.head and conn.head['revision'] == params[4] and not db.fail_head_cas
                    and conn.head['revoked'] is None and conn.head['revoke_ref'] is None):
                conn.head.update(revision=params[0])
                conn.dirty = True
                self.row = (params[0],)
            else: self.row = None
        elif 'JOIN nexus_approved_service_config_v1.revisions' in sql:
            head = conn.head
            if head is None: self.row = None
            else:
                r = conn.revisions[head['revision']]
                self.row = (head['source'], head['revoked'], head['revoke_ref'],
                            r[1], r[3], r[4], r[5], r[6], r[7], *r[8:])
                if db.corrupt_readback:
                    self.row = (*self.row[:11], b'corrupted')
        else: raise AssertionError('Unexpected configuration SQL')


class ApprovedConfigTests(unittest.TestCase):
    def setUp(self):
        self.fixture = role_fixture.ServiceConfigAdminReaderTests()
        self.fixture.setUp()
        self.db = self.fixture.db
        self.db.head = None
        self.db.revisions = {}
        self.db.sequence = 0
        self.db.approval_commits = 0
        self.db.rollbacks = 0
        self.db.lose_commit_ack = False
        self.db.fail_head_cas = False
        self.db.corrupt_readback = False
        self.fixture.store._connect = lambda: ConfigConnection(self.db)
        self.db.grants = [self.fixture.row] * 100
        self.admin = self.fixture.reader()
        self.store = GoogleApprovedServiceConfigStore(administrative_reader=self.admin, enabled=True)
        self.content = ServiceConfigContent('service', 'professional', 'unit', 30, 300, 600,
                                           'America/Sao_Paulo', NOW, NOW+timedelta(days=1))
    def approve(self, content=None, expected=None):
        return self.store.approve(self.fixture.env, content or self.content,
                                  expected_current_revision=expected)
    def load(self, **expected):
        return self.store.load_current(self.fixture.env, service_id='service',
            professional_id='professional', unit_id='unit', **expected)
    def test_explicit_approval_readback_and_immutable_replacement(self):
        first = self.approve()
        self.assertEqual(first.revision, 1)
        self.assertEqual(first.content.valid_until, self.content.valid_until)
        self.assertGreater(first.content.valid_until, self.fixture.row[2])  # role expiry != policy expiry
        self.assertEqual(first.approver_subject, 'verified-subject')
        self.assertEqual(self.load(expected_revision=1, expected_config_digest=first.config_digest), first)
        second = self.approve(replace(self.content, buffer_after_seconds=900), expected=1)
        self.assertEqual(second.source_ref, first.source_ref)
        self.assertEqual(second.supersedes_revision, 1)
        self.assertNotEqual(second.approval_event_ref, first.approval_event_ref)
        self.assertEqual(len(self.db.revisions), 2)
        self.assertEqual(self.db.revisions[1][1], 1)
        with self.assertRaises(ApprovedServiceConfigUnavailable):
            self.load(expected_revision=1, expected_config_digest=first.config_digest)
        self.assertEqual(self.load(), second)
        self.assertFalse(any(sql.startswith(('UPDATE nexus_approved_service_config_v1.revisions', 'DELETE'))
                             for sql, _ in self.db.calls))
    def test_default_off_invalid_content_and_partial_expectations(self):
        disabled = GoogleApprovedServiceConfigStore(administrative_reader=self.admin)
        with self.assertRaises(ApprovedServiceConfigUnavailable):
            disabled.approve(self.fixture.env, self.content, expected_current_revision=None)
        self.assertEqual(self.db.calls, [])
        for changes in ({'duration_minutes':0}, {'duration_minutes':True},
                        {'buffer_before_seconds':0.5}, {'buffer_after_seconds':86401},
                        {'time_zone':'Made/Up'}, {'valid_until':NOW}):
            with self.subTest(changes=changes), self.assertRaises(ApprovedServiceConfigUnavailable):
                self.approve(replace(self.content, **changes))
        for expected in ({'expected_revision':1}, {'expected_config_digest':'a'*64}):
            with self.assertRaises(ApprovedServiceConfigUnavailable): self.load(**expected)
        self.assertEqual(self.db.approval_commits, 0)
    def test_grant_revoked_before_write_blocks_approval(self):
        revoked = (*self.fixture.row[:5], True, *self.fixture.row[6:])
        self.db.grants = [self.fixture.row, self.fixture.row, revoked]
        with self.assertRaises(ApprovedServiceConfigUnavailable): self.approve()
        self.assertEqual(self.db.revisions, {})
        self.assertEqual(self.db.approval_commits, 0)
    def test_future_head_and_revoked_head_never_fall_back(self):
        first = self.approve()
        future = self.approve(replace(self.content, effective_from=NOW+timedelta(hours=1)), expected=1)
        self.assertEqual(future.revision, 2)  # acknowledged stored approval, not effective yet
        with self.assertRaises(ApprovedServiceConfigUnavailable): self.load()
        with self.assertRaises(ApprovedServiceConfigUnavailable):
            self.load(expected_revision=1, expected_config_digest=first.config_digest)
        self.db.head.update(revoked=NOW, revoke_ref='external-protected-audit')
        with self.assertRaises(ApprovedServiceConfigUnavailable): self.load()
    def test_unknown_commit_or_readback_never_retries_or_reports_success(self):
        for mode in ('lose_commit_ack', 'corrupt_readback'):
            with self.subTest(mode=mode):
                self.setUp()
                setattr(self.db, mode, True)
                with self.assertRaises(ApprovedServiceConfigUnavailable): self.approve()
                self.assertEqual(self.db.approval_commits, 1)
                self.assertEqual(len(self.db.revisions), 1)  # fake models possible committed outcome
                self.assertEqual(sum(sql.startswith('INSERT INTO nexus_approved_service_config_v1.revisions')
                                     for sql, _ in self.db.calls), 1)
    def test_head_cas_failure_and_first_only_do_not_create_second_approval(self):
        self.db.fail_head_cas = True
        with self.assertRaises(ApprovedServiceConfigUnavailable): self.approve()
        self.assertEqual(self.db.revisions, {})
        self.db.fail_head_cas = False
        first = self.approve()
        for expected in (None, first.revision+1):
            with self.assertRaises(ApprovedServiceConfigUnavailable): self.approve(expected=expected)
        self.assertEqual(len(self.db.revisions), 1)
    def test_same_transaction_grant_lock_precedes_head_and_clock_checks(self):
        self.approve()
        sqls = [sql for sql, _ in self.db.calls]
        grant_lock = next(i for i,s in enumerate(sqls) if 'admin_v1.grants' in s and 'FOR SHARE' in s)
        head_lock = next(i for i,s in enumerate(sqls) if 'SELECT source_ref,revision' in s)
        insert = next(i for i,s in enumerate(sqls) if s.startswith('INSERT INTO nexus_approved_service_config_v1.revisions'))
        self.assertLess(grant_lock, head_lock)
        self.assertLess(head_lock, insert)
        self.assertTrue(any('clock_timestamp' in s for s in sqls[insert:]))

    def test_revoked_head_cannot_be_reactivated_or_erase_revocation_audit(self):
        original = self.approve()
        self.db.head.update(revoked=NOW, revoke_ref='protected-revocation-event')
        before = deepcopy(self.db.head)
        self.db.calls.clear()
        with self.assertRaises(ApprovedServiceConfigUnavailable):
            self.approve(replace(self.content, buffer_after_seconds=900), expected=original.revision)
        self.assertEqual(self.db.head, before)
        self.assertEqual(len(self.db.revisions), 1)
        self.assertFalse(any(sql.startswith(('INSERT', 'UPDATE')) for sql, _ in self.db.calls))
