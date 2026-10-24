"""Only synthetic repositories/provider pages; no live authority established."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import Mock

from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_operator_session import (
    AuthenticatedOperatorSession, COOKIE_NAME, GoogleOAuthOperatorSessionResolver,
)
from nexus_adaptacao.google_oauth_pg_storage import StoredGoogleReadCredential
from nexus_adaptacao.google_operator_calendar_reader import (
    CurrentCalendarReadPolicy, GoogleOperatorCalendarReader,
)
from nexus_adaptacao.google_readonly import CalendarReadOnlyError

NOW = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
READ = 'https://www.googleapis.com/auth/calendar.events.readonly'


class OperatorCalendarReaderTests(unittest.TestCase):
    def setUp(self):
        self.clock = Mock(return_value=NOW)
        self.context = OperatorContext('s' * 48, 'operator', 'clinic',
            'synthetic@example.invalid', 'synthetic-subject', 'c' * 48,
            NOW + timedelta(minutes=30))
        self.sessions = Mock(return_value=AuthenticatedOperatorSession(
            self.context, NOW, False, True))
        self.resolver = GoogleOAuthOperatorSessionResolver(
            origin='https://nexus.example.invalid',
            load_session_by_digest=self.sessions, clock=self.clock)
        self.env = {'wsgi.url_scheme': 'https', 'HTTP_HOST': 'nexus.example.invalid',
                    'HTTP_COOKIE': COOKIE_NAME + '=' + 'a' * 43,
                    'QUERY_STRING': 'clinic=attacker&calendar=attacker'}
        self.policy = CurrentCalendarReadPolicy('operator', 'clinic',
            'synthetic-subject', CalendarScope(self.context.calendar_id, 'pro', 'unit'),
            'America/Sao_Paulo', 'revision-1', NOW + timedelta(minutes=20),
            read_authorized=True, clinic_consented=True, paused=False, revoked=False)
        self.policies = Mock(side_effect=lambda _: self.policy)
        self.credential = StoredGoogleReadCredential('clinic', self.context.calendar_id,
            'synthetic-subject', 'SYNTHETIC-ACCESS-' + 'x' * 32,
            NOW + timedelta(hours=1), (READ, 'openid'))
        self.vault = Mock(side_effect=lambda _: self.credential)
        self.pages = Mock(return_value={'items': []})

    def reader(self, **overrides):
        args = dict(resolve_operator=self.resolver, load_read_policy=self.policies,
            load_credential=self.vault, page_loader=self.pages, clock=self.clock)
        args.update(overrides)
        return GoogleOperatorCalendarReader(**args)

    def read(self, reader=None):
        return (reader or self.reader(enabled=True)).read(self.env,
            period_start=NOW, period_end=NOW + timedelta(days=1))

    def reject(self):
        with self.assertRaises(CalendarReadOnlyError) as got:
            self.read()
        self.assertEqual(str(got.exception), 'Authorized Calendar read unavailable')
        self.assertIsNone(got.exception.__cause__)

    def test_default_disabled_never_calls_dependencies(self):
        with self.assertRaises(CalendarReadOnlyError):
            self.read(self.reader())
        for dep in (self.clock, self.sessions, self.policies, self.vault, self.pages):
            dep.assert_not_called()

    def test_bound_readonly_pages_return_busy_not_slots_or_credentials(self):
        self.pages.side_effect = [
            {'items': [], 'nextPageToken': 'page-two'},
            {'items': [{'id': 'event-test',
                        'start': {'date': '2026-10-24'},
                        'end': {'date': '2026-10-25'}}]}]
        snapshot = self.read()
        self.assertEqual(len(snapshot.blockers), 1)
        self.assertEqual(snapshot.blockers[0].start.utcoffset(), timedelta(hours=-3))
        self.assertEqual(snapshot.professional_id, 'pro')
        self.assertEqual(snapshot.unit_id, 'unit')
        self.assertNotIn(self.credential.access_token, repr(snapshot))
        self.assertFalse(hasattr(snapshot, 'slots'))
        self.assertEqual(self.pages.call_count, 2)
        self.assertGreaterEqual(self.policies.call_count, 6)
        binding = self.vault.call_args.args[0]
        self.assertEqual(binding.calendar_id, self.context.calendar_id)

    def test_link_permission_does_not_replace_explicit_current_policy(self):
        original = self.policy
        for change in ({'read_authorized': False}, {'clinic_consented': False},
                       {'paused': True}, {'revoked': True}, {'operator_id': 'other'},
                       {'google_account': 'other'}, {'permission_version': ''},
                       {'valid_until': NOW}, {'calendar_timezone': 'invalid-zone'}):
            with self.subTest(change=change):
                self.policy = replace(original, **change)
                self.reject()
        self.vault.assert_not_called()
        self.pages.assert_not_called()

    def test_vault_mismatch_or_scope_or_expiry_denied_before_provider(self):
        original = self.credential
        for change in ({'clinic_id': 'other'}, {'google_account': 'other'},
                       {'calendar_id': 'other'}, {'granted_scopes': (READ, 'write')},
                       {'expires_at': NOW + timedelta(minutes=2)}):
            with self.subTest(change=change):
                self.credential = replace(original, **change)
                self.reject()
        self.pages.assert_not_called()

    def test_change_during_vault_denies_before_provider(self):
        def load(_):
            self.policy = replace(self.policy, permission_version='revision-2')
            return self.credential
        self.vault.side_effect = load
        self.reject()
        self.pages.assert_not_called()

    def test_revocation_during_first_page_discards_partial_and_stops_pagination(self):
        def page(*_):
            self.policy = replace(self.policy, revoked=True)
            return {'items': [], 'nextPageToken': 'page-two'}
        self.pages.side_effect = page
        self.reject()
        self.assertEqual(self.pages.call_count, 1)

    def test_session_revocation_and_errors_never_fall_back_to_empty(self):
        def page(*_):
            self.sessions.return_value = replace(self.sessions.return_value, revoked=True)
            return {'items': []}
        self.pages.side_effect = page
        self.reject()
        self.sessions.return_value = replace(self.sessions.return_value, revoked=False)
        self.pages.side_effect = RuntimeError('secret patient credential')
        self.reject()
        self.assertEqual(self.pages.call_count, 2)  # one attempt per explicit read

    def test_second_page_failure_and_expired_policy_discard_snapshot(self):
        self.pages.side_effect = [{'items': [], 'nextPageToken': 'p2'},
                                 RuntimeError('secret')]
        self.reject()
        self.assertEqual(self.pages.call_count, 2)
        def page(*_):
            self.clock.return_value = NOW + timedelta(minutes=21)
            return {'items': []}
        self.pages.side_effect = page
        self.reject()
