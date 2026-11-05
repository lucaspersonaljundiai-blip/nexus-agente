"""Synthetic repository/reader tests; no database, Google or runtime secrets."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nexus_adaptacao.google_calendar_read_policy_pg import (
    CalendarReadPolicyRejected, PostgresCalendarReadPolicyRepository,
)
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, _digest
from nexus_adaptacao.google_operator_calendar_reader import _check_read_policy

NOW = datetime(2026, 11, 4, 22, tzinfo=timezone.utc)
BINDING = dict(operator_id='synthetic-operator', clinic_id='synthetic-clinic',
               calendar_id='synthetic-calendar', google_account='synthetic-subject')
INDEX = b'i' * 32
INFINITY = object()


class Keys:
    def active(self): return 'synthetic-key', b'k' * 32
    def get(self, key_id):
        if key_id != 'synthetic-key': raise ValueError()
        return b'k' * 32


class Connection:
    autocommit = False
    def __init__(self, row):
        self.row = row
        self.executions = []
        self.committed = self.rolled_back = self.closed = False
    def cursor(self): return self
    def execute(self, sql, params):
        self.executions.append((sql, params))
        if "CASE WHEN valid_until = 'infinity'::timestamptz" not in sql:
            raise AssertionError('Expected explicit positive-infinity projection')
    def fetchone(self):
        if self.row is None: return None
        # Simulate ONLY the selected projection. This is not a PostgreSQL test.
        row = list(self.row)
        if row[1] is INFINITY: row[1] = self.executions[-1][1][0]
        return tuple(row)
    def commit(self): self.committed = True
    def rollback(self): self.rolled_back = True
    def close(self): self.closed = True


class UntilRevokedTests(unittest.TestCase):
    def setUp(self):
        self.context = OperatorContext('s'*32, BINDING['operator_id'],
            BINDING['clinic_id'], BINDING['calendar_id'], BINDING['google_account'],
            'c'*32, NOW + timedelta(hours=2))
        self.cipher = EnvelopeCipher(Keys())
        self.locator = _digest(INDEX, 'calendar-read-policy-binding', list(BINDING.values()))
        self.payload = dict(BINDING, professional_id='synthetic-professional',
            unit_id='synthetic-unit', calendar_timezone='America/Sao_Paulo')

    def build(self, *, expiry=INFINITY, flags=(True, True, False, False),
              missing=False, payload=None, tamper=False):
        encoded = json.dumps(self.payload if payload is None else payload).encode()
        envelope = self.cipher.seal('calendar-read-policy', self.locator, encoded)
        if tamper: envelope = (*envelope[:2], bytes([envelope[2][0] ^ 1])+envelope[2][1:])
        con = Connection(None if missing else (7, expiry, *flags, *envelope, NOW))
        repo = PostgresCalendarReadPolicyRepository(lambda: con, self.cipher,
            index_key=INDEX, clock=lambda: NOW)
        return repo, con

    def test_until_revoked_returns_session_deadline_without_driver_infinity(self):
        repo, con = self.build()
        policy = repo.load_read_policy(self.context)
        self.assertEqual(policy.valid_until, self.context.expires_at)
        _check_read_policy(self.context, policy, NOW)
        sql, params = con.executions[0]
        self.assertIn('THEN %s::timestamptz ELSE valid_until END', sql)
        self.assertEqual(params, (self.context.expires_at, self.locator))
        self.assertTrue(sql.startswith('SELECT '))
        self.assertEqual(len(con.executions), 1)
        self.assertTrue(con.committed and con.closed)

    def test_finite_expiry_is_not_extended_or_replaced(self):
        for expiry in (NOW + timedelta(minutes=10), NOW + timedelta(days=1)):
            with self.subTest(expiry=expiry):
                repo, _ = self.build(expiry=expiry)
                policy = repo.load_read_policy(self.context)
                self.assertEqual(policy.valid_until, expiry)
                _check_read_policy(self.context, policy, NOW)

    def test_expired_finite_policy_still_rejected(self):
        for expiry in (NOW, NOW - timedelta(seconds=1)):
            with self.subTest(expiry=expiry):
                repo, _ = self.build(expiry=expiry)
                with self.assertRaises(CalendarReadPolicyRejected):
                    repo.load_read_policy(self.context)

    def test_session_deadline_cannot_be_renewed_by_continuous_policy(self):
        repo, con = self.build()
        with self.assertRaises(CalendarReadPolicyRejected):
            repo.load_read_policy(replace(self.context, expires_at=NOW))
        self.assertFalse(con.executions)
        policy = repo.load_read_policy(self.context)
        with self.assertRaises(ValueError):
            _check_read_policy(self.context, policy, self.context.expires_at)

    def test_each_denial_flag_is_enforced_for_continuous_policy(self):
        for flags in ((False,True,False,False),(True,False,False,False),
                      (True,True,True,False),(True,True,False,True)):
            with self.subTest(flags=flags):
                repo, _ = self.build(flags=flags)
                policy = repo.load_read_policy(self.context)
                with self.assertRaises(ValueError):
                    _check_read_policy(self.context, policy, NOW)

    def test_revocation_reloaded_and_revision_change_observable(self):
        repo, con = self.build()
        original = repo.load_read_policy(self.context)
        con.row = (8, INFINITY, True, True, False, True, *con.row[6:])
        revoked = repo.load_read_policy(self.context)
        self.assertNotEqual(original, revoked)
        with self.assertRaises(ValueError): _check_read_policy(self.context, revoked, NOW)
        self.assertEqual(len(con.executions), 2)

    def test_missing_policy_and_ciphertext_tampering_fail_closed(self):
        for kwargs in ({'missing':True}, {'tamper':True}):
            with self.subTest(kwargs=kwargs):
                repo, con = self.build(**kwargs)
                with self.assertRaises(CalendarReadPolicyRejected):
                    repo.load_read_policy(self.context)
                self.assertTrue(con.closed)

    def test_encrypted_foreign_binding_rejected(self):
        for key in BINDING:
            with self.subTest(key=key):
                repo, _ = self.build(payload=dict(self.payload, **{key:'foreign'}))
                with self.assertRaises(CalendarReadPolicyRejected):
                    repo.load_read_policy(self.context)

    def test_delegation_deadline_remains_bounded(self):
        repo, _ = self.build()
        deadline = NOW + timedelta(minutes=3)
        policy = repo._load_binding(dict(BINDING), deadline)
        self.assertEqual(policy.valid_until, deadline)

    def test_naive_deadline_rejected_before_io(self):
        repo, con = self.build()
        with self.assertRaises(CalendarReadPolicyRejected):
            repo._load_binding(dict(BINDING), NOW.replace(tzinfo=None))
        self.assertFalse(con.executions)


if __name__ == '__main__': unittest.main()
