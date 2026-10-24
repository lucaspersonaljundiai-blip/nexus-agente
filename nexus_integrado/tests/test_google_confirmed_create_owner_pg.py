"""Mock DBAPI only: NOT SQL execution, concurrency, or real commit proof."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib
import os
import sys
import unittest
from unittest.mock import Mock
from nexus_adaptacao.google_create_booking import ConfirmedCreate
from nexus_adaptacao.google_confirmed_create_owner_pg import (
    TestOnlyConfirmedCreateOwner, VerifiedCreateExecution, ClaimCommitUncertain, _canonical)
from tests.test_google_create_booking import dependencies, PINS
NOW = datetime(2026, 10, 26, 12, tzinfo=timezone.utc)

class Cursor:
    def __init__(self, db): self.db = db
    def __enter__(self): return self
    def __exit__(self, *_): return False
    def execute(self, sql, params): self.db.calls.append((sql, params))
    def fetchone(self): return self.db.responses.pop(0)

class Connection:
    autocommit = False
    def __init__(self, row, *, overlap=None, legacy=None, commit_error=False):
        self.responses = [legacy, row, overlap, ('booking',)]
        self.calls = []
        self.commits = 0
        self.closed = False
        self.commit_error = commit_error
    def cursor(self): return Cursor(self)
    def commit(self):
        self.commits += 1
        if self.commit_error: raise TimeoutError('synthetic lost ACK')
    def rollback(self): pass
    def close(self): self.closed = True

class DisabledOwnerTests(unittest.TestCase):
    def test_both_gates_required_without_dependencies_or_io(self):
        for flags in ({}, {'enabled': True}, {'isolated_create_only_lab': True}):
            connect, verify = Mock(), Mock()
            owner = TestOnlyConfirmedCreateOwner(connect=connect, verify_execution=verify,
                                                 clock=lambda: NOW, **flags)
            self.assertFalse(owner.claim_confirmed(object()))
            connect.assert_not_called()
            verify.assert_not_called()

@unittest.skipUnless(os.environ.get('NEXUS_CREATE_DEPENDENCY_FIXTURE'), 'Pinned fixture required')
class ConfirmedOwnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous = {name: sys.modules.get(name) for name, *_ in PINS}
        cls.modules = dependencies(Path(os.environ['NEXUS_CREATE_DEPENDENCY_FIXTURE']))
    @classmethod
    def tearDownClass(cls):
        for name, previous in cls.previous.items():
            if previous is None: sys.modules.pop(name, None)
            else: sys.modules[name] = previous
    def setUp(self):
        intent = self.modules['nexus_adaptacao.calendar_write_candidate'].WriteIntent(
            'clinic', 'calendar@example.invalid', 'professional', 'unit', 'booking',
            'operation', 'create', NOW + timedelta(hours=1), NOW + timedelta(hours=2))
        self.command = ConfirmedCreate(intent, 'operator', 'patient-opaque', 'account',
            'service', 'slot', 'UTC', 'schedule-v1', 'confirmation', 'idempotency')
        canonical = _canonical(self.command)
        self.execution = VerifiedCreateExecution('clinic', 'confirmation',
            hashlib.sha256(canonical.encode()).hexdigest(), 'worker', 1,
            'policy-v1', NOW + timedelta(minutes=5), True)
        self.row = (2, canonical, 'confirmation', 'professional', intent.start,
            intent.end, 300, 600, 'worker', 1, 'policy-v1', self.execution.expires_at,
            'confirmed', None, 'idempotency')
    def owner(self, db, verifier=None, now=NOW):
        return TestOnlyConfirmedCreateOwner(connect=lambda: db,
            verify_execution=verifier or (lambda: self.execution), clock=lambda: now,
            enabled=True, isolated_create_only_lab=True)
    def claimed(self): return (*self.row[:12], 'claimed', None, self.row[14])
    def test_claim_check_finalize_and_no_confirmation_insert(self):
        for action in ('claim', 'check', 'applied', 'unknown'):
            db = Connection(self.row if action == 'claim' else self.claimed())
            owner = self.owner(db)
            if action == 'claim': result = owner.claim_confirmed(self.command)
            elif action == 'check': result = owner.still_claimed(self.command)
            else: result = owner.finalize_confirmed(self.command, action,
                self.command.intent.event_id if action == 'applied' else None)
            self.assertTrue(result)
            self.assertEqual(db.commits, 0 if action == 'check' else 1)
            self.assertTrue(db.closed)
            self.assertFalse(any('INSERT' in sql or 'DELETE' in sql for sql, _ in db.calls))
    def test_wrong_command_fence_buffers_legacy_unknown_fail_closed(self):
        self.assertFalse(self.owner(Connection(self.row)).claim_confirmed(
            replace(self.command, patient_ref='other')))
        for index, value in ((0, None), (1, '{}'), (6, -1), (9, 2), (12, 'unknown')):
            row = list(self.row)
            row[index] = value
            db = Connection(tuple(row))
            self.assertFalse(self.owner(db).claim_confirmed(self.command))
            self.assertEqual(db.commits, 0)
        db = Connection(self.row, legacy=(1,))
        self.assertFalse(self.owner(db).claim_confirmed(self.command))
        self.assertEqual(db.commits, 0)
    def test_overlap_query_both_buffers_and_no_expiry_or_state_release(self):
        db = Connection(self.row, overlap=(1,))
        self.assertFalse(self.owner(db).claim_confirmed(self.command))
        sql, params = db.calls[-1]
        self.assertIn('buffer_before_seconds', sql)
        self.assertIn('buffer_after_seconds', sql)
        for excluded in ('calendar_id', 'state', 'expires_at'):
            self.assertNotIn(excluded, sql)
        self.assertEqual(params, ('clinic', 'professional', 'booking',
            self.command.intent.end, 600, self.command.intent.start, 300))
        self.assertEqual(db.commits, 0)
    def test_revocation_expiry_changed_execution_blocks_update(self):
        for bad in (replace(self.execution, authorized=False),
                    replace(self.execution, fence=2), replace(self.execution, expires_at=NOW)):
            db = Connection(self.row)
            verifier = Mock(side_effect=[self.execution, bad])
            self.assertFalse(self.owner(db, verifier).claim_confirmed(self.command))
            self.assertFalse(any('UPDATE trinity' in sql for sql, _ in db.calls))
        db = Connection(self.row)
        self.assertFalse(self.owner(db, now=self.execution.expires_at).claim_confirmed(self.command))
        self.assertEqual(db.calls, [])
    def test_unknown_commit_ack_never_reports_success_or_retries(self):
        for action in ('claim', 'finalize'):
            db = Connection(self.row if action == 'claim' else self.claimed(), commit_error=True)
            owner = self.owner(db)
            if action == 'claim':
                with self.assertRaisesRegex(ClaimCommitUncertain, '^Confirmed claim unavailable$'):
                    owner.claim_confirmed(self.command)
            else:
                self.assertFalse(owner.finalize_confirmed(
                    self.command, 'applied', self.command.intent.event_id))
            self.assertEqual(db.commits, 1)
            self.assertEqual(sum('UPDATE trinity' in sql for sql, _ in db.calls), 1)
            self.assertTrue(db.closed)
    def test_wrong_event_and_failed_cas_cannot_finalize(self):
        db = Connection(self.claimed())
        self.assertFalse(self.owner(db).finalize_confirmed(self.command, 'applied', 'foreign'))
        self.assertEqual(db.calls, [])
        db = Connection(self.row)
        db.responses[-1] = None
        self.assertFalse(self.owner(db).claim_confirmed(self.command))
        self.assertEqual(db.commits, 0)

    def test_lost_claim_ack_propagates_through_pinned_coordinator_without_provider(self):
        db = Connection(self.row, commit_error=True)
        owner = self.owner(db)
        command = self.command
        class Bridge:
            def claim(self, booking_id, slot_key):
                return owner.claim_confirmed(command)
        writer = Mock()
        coordinate = self.modules['trinity_booking_boundary'].coordinate_booking
        with self.assertRaisesRegex(ClaimCommitUncertain, '^Confirmed claim unavailable$'):
            coordinate(command.intent.booking_id, command.idempotency_key, Bridge(), writer)
        writer.attempt.assert_not_called()
        self.assertEqual(db.commits, 1)
