"""Real AES and real session resolver/store over scripted DBAPI, not PostgreSQL.

No identity issued, schema executed, role provisioned, network or approval action.
"""
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import unittest
from unittest.mock import Mock

from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_operator_session import (
    AuthenticatedOperatorSession, GoogleOAuthOperatorSessionResolver, COOKIE_NAME)
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_adaptacao.google_service_config_admin_pg import (
    PostgresServiceConfigAdminReader, ServiceConfigAuthorityUnavailable)

NOW = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
PURPOSE = 'service-config-administrator-v1'


class Keys:
    def active(self): return 'fixture-only', b'e' * 32
    def get(self, key_id):
        if key_id != 'fixture-only': raise ValueError()
        return b'e' * 32


class Database:
    def __init__(self):
        self.calls = []
        self.grants = []
        self.session = None
        self.session_reads = 0
        self.revoke_second_session = False
        self.isolation = 'read committed'
        self.now = NOW
    def connect(self): return Connection(self)


class Connection:
    autocommit = False
    def __init__(self, db): self.db = db
    def cursor(self): return Cursor(self.db)
    def commit(self): pass
    def rollback(self): pass
    def close(self): pass


class Cursor:
    def __init__(self, db): self.db = db
    def close(self): pass
    def execute(self, sql, params=()):
        self.db.calls.append((sql, params))
        if sql == 'SELECT clock_timestamp()': self.row = (self.db.now,)
        elif sql == 'SHOW transaction_isolation': self.row = (self.db.isolation,)
        elif 'FROM nexus_operator_v1.sessions' in sql:
            self.db.session_reads += 1
            self.row = (None if self.db.revoke_second_session and self.db.session_reads == 2
                        else self.db.session)
        elif 'FROM nexus_service_config_admin_v1.grants' in sql:
            self.row = self.db.grants.pop(0)
        else: raise AssertionError('Unexpected SQL')
    def fetchone(self): return self.row


class ServiceConfigAdminReaderTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.store = PostgresOperatorLoginStore(self.db.connect, EnvelopeCipher(Keys()), index_key=b'i'*32)
        self.clock = Mock(return_value=NOW)
        self.resolver = GoogleOAuthOperatorSessionResolver(origin='https://example.invalid',
            load_session_by_digest=self.store.load_session_by_digest, clock=self.clock)
        self.env = {'wsgi.url_scheme': 'https', 'HTTP_HOST': 'example.invalid',
                    'HTTP_COOKIE': COOKIE_NAME + '=' + 'a'*43}
        self.context = OperatorContext('s'*48, 'operator', 'clinic', 'calendar@example.invalid',
                                      'verified-subject', 'c'*48, NOW+timedelta(minutes=30))
        record = AuthenticatedOperatorSession(self.context, NOW, False, True)
        session_hash = sha256(b'nexus-operator-session-v1\0' + b'a'*43).digest()
        subject_hash = self.store._index('subject', ['https://accounts.google.com', 'verified-subject'])
        principal = dict(issuer='https://accounts.google.com', subject='verified-subject',
                         operator_id='operator', clinic_id='clinic',
                         calendar_id='calendar@example.invalid', google_link_authorized=True)
        self.db.session = (subject_hash, self.context.expires_at, False,
            *self.store._seal('operator-session', session_hash, asdict(record)),
            *self.store._seal('operator-principal', subject_hash, principal))
        self.binding = dict(issuer='https://accounts.google.com', subject='verified-subject',
            operator_id='operator', clinic_id='clinic', calendar_id='calendar@example.invalid',
            service_id='service', professional_id='professional', unit_id='unit')
        self.locator = self.store._index(PURPOSE, list(self.binding.values()))
        self.row = self.grant()
        self.db.grants = [self.row, self.row]

    def grant(self, **changes):
        body = dict(self.binding, grant_ref='separately-provisioned-grant', permission='approve_service_config')
        body.update(changes)
        return (7, NOW-timedelta(minutes=1), NOW+timedelta(minutes=10), True, False, False,
                *self.store._seal(PURPOSE, self.locator, body))

    def reader(self, enabled=True):
        return PostgresServiceConfigAdminReader(session_store=self.store,
            resolve_operator=self.resolver, clock=self.clock, enabled=enabled)

    def read(self, **scope):
        return self.reader().read(self.env, **(dict(service_id='service',
            professional_id='professional', unit_id='unit') | scope))

    def rejected(self, **scope):
        with self.assertRaisesRegex(ServiceConfigAuthorityUnavailable,
                                    '^Service configuration authority unavailable$') as error:
            self.read(**scope)
        self.assertIsNone(error.exception.__cause__)

    def test_exact_protected_grant_is_purpose_specific_and_select_only(self):
        result = self.read()
        self.assertEqual(result.permission, 'approve_service_config')
        self.assertEqual((result.subject, result.revision), ('verified-subject', 7))
        self.assertEqual(self.db.session_reads, 2)
        role_queries = [(sql, args) for sql, args in self.db.calls if 'admin_v1.grants' in sql]
        self.assertEqual(len(role_queries), 2)
        self.assertTrue(all(args == (self.locator,) for _, args in role_queries))
        self.assertTrue(all(sql.startswith(('SELECT', 'SHOW')) for sql, _ in self.db.calls))
        self.assertNotIn('verified-subject', repr(result))
        self.assertFalse(hasattr(result, 'google_write_authorized'))

    def test_default_off_and_wrong_session_custody_do_not_call_database(self):
        reader = PostgresServiceConfigAdminReader(session_store=self.store,
            resolve_operator=self.resolver, clock=self.clock)
        with self.assertRaises(ServiceConfigAuthorityUnavailable):
            reader.read(self.env, service_id='service', professional_id='professional', unit_id='unit')
        self.assertEqual(self.db.calls, [])
        other = PostgresOperatorLoginStore(self.db.connect, EnvelopeCipher(Keys()), index_key=b'i'*32)
        with self.assertRaises(ValueError):
            PostgresServiceConfigAdminReader(session_store=other, resolve_operator=self.resolver, clock=self.clock)
        arbitrary = GoogleOAuthOperatorSessionResolver(origin='https://example.invalid',
            load_session_by_digest=lambda _: None, clock=self.clock)
        with self.assertRaises(ValueError):
            PostgresServiceConfigAdminReader(session_store=self.store, resolve_operator=arbitrary, clock=self.clock)

    def test_link_permission_alone_missing_denied_paused_revoked_or_expired_role_fails(self):
        bad_rows = [None]
        for index, value in ((0, True), (1, NOW+timedelta(seconds=1)), (2, NOW),
                             (3, False), (3, 1), (4, True), (5, True)):
            changed = list(self.row)
            changed[index] = value
            bad_rows.append(tuple(changed))
        for row in bad_rows:
            with self.subTest(row_kind=type(row).__name__):
                self.db.grants = [row]
                self.rejected()

    def test_exact_subject_scope_permission_and_cipher_binding_required(self):
        for field in self.binding:
            with self.subTest(field=field):
                self.db.grants = [self.grant(**{field: 'other'})]
                self.rejected()
        self.db.grants = [self.grant(permission='google_write')]
        self.rejected()
        self.db.grants = [self.row]
        self.rejected(service_id='other')  # locator/AAD mismatch, not a wildcard

    def test_session_revocation_and_role_revision_change_during_recheck_fail(self):
        self.db.revoke_second_session = True
        self.rejected()
        self.db.revoke_second_session = False
        self.db.session_reads = 0
        changed = (8, *self.row[1:])
        self.db.grants = [self.row, changed]
        self.rejected()
        self.db.grants = [self.row, (*self.row[:5], True, *self.row[6:])]
        self.rejected()

    def test_wrong_isolation_server_clock_rollback_and_scope_types_fail(self):
        self.db.isolation = 'repeatable read'
        self.rejected()
        self.db.isolation = 'read committed'
        self.db.now = NOW-timedelta(seconds=1)
        self.rejected()
        self.db.now = NOW
        self.rejected(service_id=True)
        self.clock.side_effect = [NOW, NOW, NOW, NOW-timedelta(seconds=1)]
        self.rejected()
