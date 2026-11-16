"""READ-only Google busy evidence from the existing encrypted OAuth vault.

Fake vault and fake provider only. No external network, consent, or patient data.
"""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from scripts.v6_existing_google_read_vault_adapter import (
    read_v6_test_busy_from_existing_vault, V6GoogleReadUnavailable,
)
from nexus_integrado.nexus_adaptacao.google_oauth_backend_http import (
    OperatorContext,
)
from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import (
    PostgresOAuthStorage, StoredGoogleReadCredential,
)
from nexus_integrado.nexus_adaptacao.google_oauth_readonly_preflight import (
    calendar_scope_profile,
)
from nexus_integrado.nexus_adaptacao.google_readonly import GoogleBusySnapshot


class V6ExistingGoogleReadVaultTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 16, 14, 0, tzinfo=timezone.utc)
        self.calendar = "v6-ci@group.calendar.google.com"
        self.context = OperatorContext(
            "s" * 40, "operator-ci", "clinic-ci", self.calendar,
            "synthetic-ci@example.com", "c" * 40,
            self.now + timedelta(minutes=30))
        self.start = self.now + timedelta(hours=2)
        self.end = self.start + timedelta(hours=1)
        self.credential = StoredGoogleReadCredential(
            "clinic-ci", self.calendar, "synthetic-ci@example.com",
            "synthetic-read-bearer-" + "q"*64,
            self.now + timedelta(minutes=25),
            calendar_scope_profile(write=False))
        self.vault = object.__new__(PostgresOAuthStorage)
        self.vault.load_read_credential = lambda binding: self.credential
        self.approved = [True]
        self.calls = []

    def read(self, *, enabled=True):
        def fake_reader(**kwargs):
            self.calls.append(kwargs)
            return GoogleBusySnapshot(
                self.calendar, "doctor-ci", "unit-ci",
                self.start, self.end, self.now, (), "fake-ci-fingerprint")
        with patch("scripts.v6_existing_google_read_vault_adapter.read_scoped_google_busy",
                   side_effect=fake_reader):
            return read_v6_test_busy_from_existing_vault(
                operator_context=self.context, read_vault=self.vault,
                expected_calendar_id=self.calendar,
                professional_id="doctor-ci", unit_id="unit-ci",
                period_start=self.start, period_end=self.end,
                clock=lambda: self.now,
                private_read_authority=lambda *args: self.approved[0],
                page_loader=lambda url, headers: {}, enabled=enabled)

    def test_only_exact_read_vault_and_operator_yields_busy_evidence(self):
        evidence = self.read()
        self.assertIs(type(evidence), GoogleBusySnapshot)
        self.assertEqual(evidence.blockers, ())
        self.assertEqual(len(self.calls), 1)
        grant = self.calls[0]["grant"]
        self.assertEqual(grant.calendar_ids, (self.calendar,))
        self.assertTrue(grant.operator_authorized_upstream)
        self.assertFalse(grant.integration_paused)
        self.assertNotIn(self.credential.access_token, repr(grant))

    def test_disabled_never_issues_provider_read(self):
        with self.assertRaises(V6GoogleReadUnavailable):
            self.read(enabled=False)
        self.assertEqual(self.calls, [])

    def test_no_current_operator_approval_denied_before_read(self):
        self.approved[0] = False
        with self.assertRaises(V6GoogleReadUnavailable):
            self.read()
        self.assertEqual(self.calls, [])

    def test_revoked_during_provider_read_denied_after(self):
        def fake_reader(**kwargs):
            self.approved[0] = False
            return GoogleBusySnapshot(
                self.calendar, "doctor-ci", "unit-ci",
                self.start, self.end, self.now, (), "fake-ci")
        with patch("scripts.v6_existing_google_read_vault_adapter.read_scoped_google_busy",
                   side_effect=fake_reader):
            with self.assertRaises(V6GoogleReadUnavailable):
                read_v6_test_busy_from_existing_vault(
                    operator_context=self.context, read_vault=self.vault,
                    expected_calendar_id=self.calendar,
                    professional_id="doctor-ci", unit_id="unit-ci",
                    period_start=self.start, period_end=self.end,
                    clock=lambda: self.now,
                    private_read_authority=lambda *args: self.approved[0],
                    enabled=True)

    def test_incomplete_busy_coverage_is_rejected(self):
        def wrong_coverage(**kwargs):
            return GoogleBusySnapshot(
                self.calendar, "doctor-ci", "unit-ci",
                self.start + timedelta(minutes=15), self.end,
                self.now, (), "partial-only")
        with patch("scripts.v6_existing_google_read_vault_adapter.read_scoped_google_busy",
                   side_effect=wrong_coverage):
            with self.assertRaises(V6GoogleReadUnavailable):
                read_v6_test_busy_from_existing_vault(
                    operator_context=self.context, read_vault=self.vault,
                    expected_calendar_id=self.calendar,
                    professional_id="doctor-ci", unit_id="unit-ci",
                    period_start=self.start, period_end=self.end,
                    clock=lambda: self.now,
                    private_read_authority=lambda *args: self.approved[0],
                    enabled=True)

    def test_refresh_token_change_during_read_denied(self):
        count = [0]
        def vault_reader(binding):
            count[0] += 1
            return (self.credential if count[0] == 1 else replace(
                self.credential,
                access_token="changed-synthetic-token-"+"r"*64))
        self.vault.load_read_credential = vault_reader
        with self.assertRaises(V6GoogleReadUnavailable):
            self.read()
        self.assertEqual(count[0], 2)

    def test_wrong_account_calendar_or_scope_denied(self):
        self.credential = replace(
            self.credential, google_account="different@example.com")
        with self.assertRaises(V6GoogleReadUnavailable):
            self.read()
        self.credential = replace(
            self.credential, google_account="synthetic-ci@example.com",
            granted_scopes=("https://www.googleapis.com/auth/calendar.events",))
        with self.assertRaises(V6GoogleReadUnavailable):
            self.read()
        self.credential = replace(
            self.credential, granted_scopes=calendar_scope_profile(write=False),
            calendar_id="other@example.com")
        with self.assertRaises(V6GoogleReadUnavailable):
            self.read()

    def test_credential_about_to_expire_rejected(self):
        self.credential = replace(
            self.credential, expires_at=self.now + timedelta(seconds=80))
        with self.assertRaises(V6GoogleReadUnavailable):
            self.read()
        self.assertEqual(self.calls, [])

    def test_vault_exception_is_sanitized(self):
        def unavailable(_):
            raise OSError("synthetic-token-must-not-appear")
        self.vault.load_read_credential = unavailable
        with self.assertRaises(V6GoogleReadUnavailable) as ctx:
            self.read()
        self.assertNotIn("token", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
