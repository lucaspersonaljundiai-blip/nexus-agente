"""Runtime ACL regression at the public connection boundary; no network/DDL."""
import sys
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

from nexus_integrado.nexus_adaptacao.v6_google_write_connection import (
    DATABASE, HOST, ROLE, connect_v6_write,
)


DSN = f'postgresql://{ROLE}:synthetic-test-password@{HOST}/{DATABASE}?sslmode=require'
LEGACY_GRANTS = {
    ('conversations', 'SELECT'), ('conversations', 'INSERT'), ('conversations', 'UPDATE'),
    ('outbox', 'SELECT'), ('outbox', 'INSERT'), ('outbox', 'UPDATE'),
    ('inbox', 'SELECT'), ('inbox', 'INSERT'), ('media_assets', 'SELECT'),
}
RESUME_GRANTS = {('intake_resumptions', 'SELECT'), ('intake_resumptions', 'INSERT')}
MEDICAL_GRANTS = {('medical_approvals', 'SELECT')}
SESSION_GRANTS = {
    ('v8_session_sessions', 'SELECT'),
    ('v8_session_inbox', 'SELECT'), ('v8_session_inbox', 'INSERT'),
    ('v8_session_outbox', 'SELECT'),
}
INTAKE_GRANTS = {
    ('v8_intake_states', 'SELECT'), ('v8_intake_outbox', 'SELECT'),
    ('v8_intake_inbox', 'SELECT'), ('v8_intake_inbox', 'INSERT'),
}
AUDIO_GRANTS = {('v8_intake_audio_outbox', 'SELECT')}
SERVICE_MODULE = 'nexus_integrado.nexus_adaptacao.google_service_scram_pg'


class CatalogConnection:
    """Read-only catalog answers, independent of the implementation's set math."""
    def __init__(self, grants, *, additional=None, schema_create=False,
                 elevated=False, membership=False, policy_update=False):
        self.grants = tuple(grants)
        self.additional = [('nexus_v7_test',)] if additional is None else additional
        self.schema_create = schema_create
        self.elevated = elevated
        self.membership = membership
        self.policy_update = policy_update
        self.closed = False
        self.closes = 0
        self.rollbacks = 0
        self.checked = []

    def cursor(self):
        return CatalogCursor(self)

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True
        self.closes += 1


class CatalogCursor:
    def __init__(self, connection):
        self.connection = connection
        self.rows = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=None):
        conn = self.connection
        if 'current_database(),current_user,session_user' in query:
            conn.checked.append('identity')
            self.rows = [(DATABASE, ROLE, ROLE, conn.elevated, False, False, False)]
        elif 'FROM pg_auth_members' in query:
            conn.checked.append('membership')
            self.rows = [(conn.membership,)]
        elif "nspname LIKE 'nexus_%'" in query:
            conn.checked.append('additional-schemas')
            self.rows = conn.additional
        elif "has_schema_privilege(current_user,'nexus_v7_test','CREATE')" in query:
            conn.checked.append('v7-create')
            self.rows = [(conn.schema_create,)]
        elif 'CROSS JOIN unnest' in query:
            conn.checked.append('v7-table-grants')
            self.rows = conn.grants
        elif 'FROM pg_namespace WHERE nspname=%s' in query:
            conn.checked.append(params[0])
            self.rows = [(True, True, False)]
        elif 'FROM pg_class WHERE oid=to_regclass(%s)' in query:
            table = params[0]
            conn.checked.append(table)
            mutable = table != 'nexus_v6_google_write_policy_v1.policies'
            self.rows = [(True, True, mutable, mutable,
                          conn.policy_update if not mutable else False,
                          False, False, False)]
        else:
            raise AssertionError('Unexpected catalog query')

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


class ResumeConnectionPermissionTests(unittest.TestCase):
    def connect(self, connection):
        # This boundary test does not exercise libpq/SCRAM itself. Inject the
        # factory module so it requires neither a real driver nor a server.
        adapter = ModuleType(SERVICE_MODULE)
        factory = adapter.connect_service = Mock(return_value=connection)
        with patch.dict(sys.modules, {SERVICE_MODULE: adapter}):
            result = connect_v6_write(DSN)
        factory.assert_called_once_with(
            DSN, sslmode='require', connect_timeout=5, autocommit=False,
            options='-c statement_timeout=5000 -c lock_timeout=2000')
        return result

    def assert_allowed(self, grants, **kwargs):
        connection = CatalogConnection(grants, **kwargs)
        self.assertIs(self.connect(connection), connection)
        self.assertFalse(connection.closed)
        self.assertEqual((connection.rollbacks, connection.closes), (1, 0))
        # The extension must not short-circuit the original protected schemas
        # or the read-only WRITE policy checks after the V7 catalog query.
        for item in ('identity', 'membership',
                     'nexus_v6_google_write_oauth_v1',
                     'nexus_v6_google_write_policy_v1',
                     'nexus_v6_google_write_oauth_v1.intents',
                     'nexus_v6_google_write_oauth_v1.credential_locks',
                     'nexus_v6_google_write_oauth_v1.credentials',
                     'nexus_v6_google_write_policy_v1.policies'):
            self.assertIn(item, connection.checked)
        return connection

    def assert_denied(self, grants, **kwargs):
        connection = CatalogConnection(grants, **kwargs)
        with self.assertRaisesRegex(ValueError, '^Private V6 WRITE identity unavailable$'):
            self.connect(connection)
        self.assertTrue(connection.closed)
        self.assertEqual(connection.closes, 1)
        self.assertEqual(connection.rollbacks, 0)

    def test_legacy_v6_without_v7_access_still_connects(self):
        connection = self.assert_allowed((), additional=[])
        self.assertNotIn('v7-table-grants', connection.checked)

    def test_legacy_v7_and_read_only_medical_extension_still_connect(self):
        for optional in (set(), MEDICAL_GRANTS):
            with self.subTest(optional=optional):
                self.assert_allowed(LEGACY_GRANTS | optional)

    def test_exact_resume_pair_is_allowed_with_or_without_medical_extension(self):
        for optional in (set(), MEDICAL_GRANTS):
            with self.subTest(optional=optional):
                self.assert_allowed(LEGACY_GRANTS | RESUME_GRANTS | optional)

    def test_incomplete_resume_pair_is_denied(self):
        for privilege in ('SELECT', 'INSERT'):
            with self.subTest(privilege=privilege):
                self.assert_denied(LEGACY_GRANTS | {('intake_resumptions', privilege)})

    def test_exact_session_receiver_group_is_optional_and_independent_of_prior_extensions(self):
        for resume in (set(), RESUME_GRANTS):
            for medical in (set(), MEDICAL_GRANTS):
                for session in (set(), SESSION_GRANTS):
                    with self.subTest(resume=bool(resume), medical=bool(medical), session=bool(session)):
                        self.assert_allowed(LEGACY_GRANTS | resume | medical | session)

    def test_every_nonempty_partial_session_group_is_denied(self):
        privileges = sorted(SESSION_GRANTS)
        for mask in range(1, (1 << len(privileges)) - 1):
            partial = {item for index, item in enumerate(privileges) if mask & (1 << index)}
            with self.subTest(partial=partial):
                self.assert_denied(LEGACY_GRANTS | RESUME_GRANTS | MEDICAL_GRANTS | partial)

    def test_receiver_cannot_mutate_sessions_or_read_owner_only_journals_and_claims(self):
        tables = ('v8_session_sessions', 'v8_session_inbox', 'v8_session_outbox',
                  'v8_session_events', 'v8_session_booking_claims', 'v8_session_epochs')
        privileges = ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER')
        for table in tables:
            for privilege in privileges:
                extra = (table, privilege)
                if extra in SESSION_GRANTS:
                    continue
                with self.subTest(extra=extra):
                    self.assert_denied(LEGACY_GRANTS | RESUME_GRANTS | MEDICAL_GRANTS | SESSION_GRANTS | {extra})

    def test_session_grants_do_not_replace_legacy_permissions_or_complete_partial_resume(self):
        for missing in LEGACY_GRANTS:
            with self.subTest(missing=missing):
                self.assert_denied((LEGACY_GRANTS - {missing}) | SESSION_GRANTS | RESUME_GRANTS | MEDICAL_GRANTS)
        for permission in ('SELECT', 'INSERT'):
            with self.subTest(partial_resume=permission):
                self.assert_denied(LEGACY_GRANTS | SESSION_GRANTS | {('intake_resumptions', permission)})

    def test_exact_session_group_never_weakens_identity_schema_or_read_only_policy(self):
        cases = ({'elevated': True}, {'membership': True}, {'schema_create': True},
                 {'additional': [('nexus_v7_test',), ('nexus_unexpected',)]},
                 {'policy_update': True})
        for options in cases:
            with self.subTest(options=options):
                self.assert_denied(LEGACY_GRANTS | RESUME_GRANTS | MEDICAL_GRANTS | SESSION_GRANTS, **options)

    def test_resume_provenance_cannot_gain_mutation_or_other_privileges(self):
        for privilege in ('UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'):
            with self.subTest(privilege=privilege):
                self.assert_denied(LEGACY_GRANTS | RESUME_GRANTS |
                                   {('intake_resumptions', privilege)})

    def test_extra_privileges_on_existing_or_unknown_tables_are_denied(self):
        extras = (('inbox', 'UPDATE'), ('media_assets', 'INSERT'),
                  ('medical_approvals', 'INSERT'), ('medical_approvals', 'UPDATE'),
                  ('unexpected_extension', 'SELECT'))
        for extra in extras:
            with self.subTest(extra=extra):
                self.assert_denied(LEGACY_GRANTS | RESUME_GRANTS | MEDICAL_GRANTS | {extra})

    def test_optional_resume_pair_does_not_replace_missing_legacy_permission(self):
        for missing in (('outbox', 'UPDATE'), ('inbox', 'INSERT'), ('media_assets', 'SELECT')):
            with self.subTest(missing=missing):
                self.assert_denied((LEGACY_GRANTS - {missing}) | RESUME_GRANTS)

    def test_original_identity_schema_and_policy_restrictions_remain_enforced(self):
        cases = ({'elevated': True}, {'membership': True}, {'schema_create': True},
                 {'additional': [('nexus_v7_test',), ('nexus_unexpected',)]},
                 {'policy_update': True})
        for options in cases:
            with self.subTest(options=options):
                self.assert_denied(LEGACY_GRANTS | RESUME_GRANTS, **options)

    def test_exact_fresh_intake_permissions_require_full_session_permissions(self):
        self.assert_allowed(LEGACY_GRANTS | SESSION_GRANTS | INTAKE_GRANTS)
        self.assert_denied(LEGACY_GRANTS | INTAKE_GRANTS)
        for missing in INTAKE_GRANTS:
            with self.subTest(missing=missing):
                self.assert_denied(LEGACY_GRANTS | SESSION_GRANTS | (INTAKE_GRANTS - {missing}))

    def test_fresh_runtime_cannot_advance_state_send_or_read_owner_journals(self):
        for table in ('v8_intake_states', 'v8_intake_inbox', 'v8_intake_outbox', 'v8_intake_events'):
            for permission in ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'):
                extra = (table, permission)
                if extra not in INTAKE_GRANTS:
                    with self.subTest(extra=extra):
                        self.assert_denied(LEGACY_GRANTS | SESSION_GRANTS | INTAKE_GRANTS | {extra})

    def test_audio_receipt_lookup_requires_complete_intake_and_session_groups(self):
        self.assert_allowed(LEGACY_GRANTS | SESSION_GRANTS | INTAKE_GRANTS | AUDIO_GRANTS)
        self.assert_denied(LEGACY_GRANTS | SESSION_GRANTS | AUDIO_GRANTS)
        self.assert_denied(LEGACY_GRANTS | INTAKE_GRANTS | AUDIO_GRANTS)

    def test_audio_receiver_cannot_claim_send_or_read_transcription_attestations(self):
        complete = LEGACY_GRANTS | SESSION_GRANTS | INTAKE_GRANTS | AUDIO_GRANTS
        for table in ('v8_intake_audio_outbox', 'v8_intake_voice'):
            for permission in ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'):
                if (table, permission) not in AUDIO_GRANTS:
                    with self.subTest(table=table, permission=permission):
                        self.assert_denied(complete | {(table, permission)})

    def test_native_receipt_reads_are_optional_but_require_the_original_session_group(self):
        native = {('v8_session_briefings', 'SELECT'), ('v8_change_receipt_routes', 'SELECT')}
        for extra in (native, {('v8_session_briefings', 'SELECT')}, {('v8_change_receipt_routes', 'SELECT')}):
            self.assert_allowed(LEGACY_GRANTS | SESSION_GRANTS | extra)
            self.assert_denied(LEGACY_GRANTS | extra)

    def test_native_receipt_access_cannot_grant_effects_or_private_change_evidence(self):
        complete = LEGACY_GRANTS | SESSION_GRANTS | {
            ('v8_session_briefings', 'SELECT'), ('v8_change_receipt_routes', 'SELECT')}
        for table in ('v8_booking_current', 'v8_change_operations', 'v8_change_inbox',
                      'v8_change_events', 'v8_change_outbox', 'v8_session_briefing_deliveries',
                      'v8_session_briefings', 'v8_change_receipt_routes'):
            for permission in ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'):
                if (table, permission) not in complete:
                    with self.subTest(table=table, permission=permission):
                        self.assert_denied(complete | {(table, permission)})


if __name__ == '__main__':
    unittest.main()
