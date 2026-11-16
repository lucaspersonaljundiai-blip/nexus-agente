"""Pure tests of the existing encrypted OAuth policy+vault V6 bridge.

No real OAuth, token exchange, network access or database queries. All values
are fabricated; private policy/lease callback controls every permission.
"""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from scripts.v6_existing_google_write_vault_adapter import (
    build_authorized_v6_google_candidate, V6GoogleBindingUnavailable,
)
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, WriteIntent,
)
from nexus_integrado.nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import (
    PostgresWriteCredentialVault, StoredWriteCredentialSnapshot,
)
from nexus_integrado.nexus_adaptacao.google_write_policy_pg import (
    PostgresWritePolicyRepository, CurrentWritePolicy,
)
from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES


class TestExistingGoogleWriteVaultBridge(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 16, 14, 0, tzinfo=timezone.utc)
        self.calendar = "v6-test-ci@group.calendar.google.com"
        self.context = OperatorContext(
            "s" * 40, "operator-ci", "clinic-ci", self.calendar,
            "only-fabricated-ci@example.com", "c" * 40,
            self.now + timedelta(minutes=30))
        self.credential = StoredWriteCredentialSnapshot(
            "operator-ci", "clinic-ci", self.calendar,
            "only-fabricated-ci@example.com", "a" * 64,
            "fabricated-ci-token" + "a" * 64,
            self.now + timedelta(minutes=25), WRITE_SCOPES)
        self.policy = CurrentWritePolicy(
            "operator-ci", "clinic-ci", self.calendar,
            "only-fabricated-ci@example.com", "doctor-ci", "unit-ci",
            "policy-ci", "consent-ci", "a" * 64, 4,
            self.now + timedelta(minutes=20),
            write_enrollment_authorized=True,
            clinic_write_consented=True, create_authorized=True,
            paused=False, revoked=False)
        # Existing classes are injected ONLY from the already-approved
        # private host. Blank test objects never open a DB or token vault.
        self.vault = object.__new__(PostgresWriteCredentialVault)
        self.repo = object.__new__(PostgresWritePolicyRepository)
        self.vault.load_access_snapshot = lambda context: self.credential
        self.repo.load_policy = lambda context, **kwargs: self.policy
        self.lease = [True]
        self.transport_calls = []
        self.intent = WriteIntent(
            "clinic-ci", self.calendar, "doctor-ci", "unit-ci",
            "nia-v6-ci:operation-ci", "operation-ci", "create",
            self.now + timedelta(hours=3),
            self.now + timedelta(hours=3, minutes=30))

    def build(self, *, enabled=True):
        return build_authorized_v6_google_candidate(
            operator_context=self.context, credential_vault=self.vault,
            policy_repository=self.repo, professional_id="doctor-ci",
            unit_id="unit-ci", expected_calendar_id=self.calendar,
            transport=lambda request: self.transport_calls.append(request),
            clock=lambda: self.now,
            private_prewrite_check=lambda intent:
                self.lease[0] and intent == self.intent,
            enabled=enabled)

    def test_binds_exact_existing_vault_and_current_policy(self):
        candidate = self.build()
        self.assertIs(type(candidate), CalendarWriteCandidate)
        self.assertEqual(candidate.grant.calendar_id, self.calendar)
        self.assertEqual(candidate.grant.scopes, WRITE_SCOPES)
        self.assertTrue(candidate.prewrite_check(self.intent))
        self.assertEqual(self.transport_calls, [])
        self.assertNotIn("fabricated-ci-token", repr(candidate.grant))

    def test_exact_token_native_https_transport_is_explicit_opt_in(self):
        from scripts.v6_google_https_transport import V6GoogleHTTPSClient
        candidate = build_authorized_v6_google_candidate(
            operator_context=self.context, credential_vault=self.vault,
            policy_repository=self.repo, professional_id="doctor-ci",
            unit_id="unit-ci", expected_calendar_id=self.calendar,
            clock=lambda: self.now,
            private_prewrite_check=lambda intent:
                self.lease[0] and intent == self.intent,
            enable_google_https_transport=True, enabled=True)
        self.assertIs(type(candidate.transport), V6GoogleHTTPSClient)
        self.assertIs(type(candidate), CalendarWriteCandidate)
        self.assertTrue(candidate.prewrite_check(self.intent))
        self.assertNotIn(self.credential.access_token, repr(candidate.transport))
        self.assertEqual(self.transport_calls, [])

    def test_native_https_requires_explicit_second_enable(self):
        with self.assertRaises(V6GoogleBindingUnavailable):
            build_authorized_v6_google_candidate(
                operator_context=self.context, credential_vault=self.vault,
                policy_repository=self.repo, professional_id="doctor-ci",
                unit_id="unit-ci", expected_calendar_id=self.calendar,
                clock=lambda: self.now,
                private_prewrite_check=lambda _: True,
                enabled=True)
        with self.assertRaises(V6GoogleBindingUnavailable):
            build_authorized_v6_google_candidate(
                operator_context=self.context, credential_vault=self.vault,
                policy_repository=self.repo, professional_id="doctor-ci",
                unit_id="unit-ci", expected_calendar_id=self.calendar,
                clock=lambda: self.now,
                private_prewrite_check=lambda _: True,
                enable_google_https_transport=True, enabled=False)

    def test_disabled_by_default(self):
        with self.assertRaises(V6GoogleBindingUnavailable):
            self.build(enabled=False)
        self.assertEqual(self.transport_calls, [])

    def test_missing_vault_or_policy_denies(self):
        self.repo.load_policy = lambda *_args, **_kwargs: None
        with self.assertRaises(V6GoogleBindingUnavailable):
            self.build()
        self.repo.load_policy = lambda *_args, **_kwargs: self.policy
        self.vault.load_access_snapshot = lambda *_args: None
        with self.assertRaises(V6GoogleBindingUnavailable):
            self.build()

    def test_wrong_calendar_or_account_denied(self):
        self.policy = replace(self.policy, calendar_id="other@group.calendar.google.com")
        with self.assertRaises(V6GoogleBindingUnavailable):
            self.build()
        self.policy = replace(self.policy, calendar_id=self.calendar)
        self.credential = replace(self.credential, google_account="wrong@example.com")
        with self.assertRaises(V6GoogleBindingUnavailable):
            self.build()

    def test_revoke_or_pause_is_rechecked_before_write(self):
        candidate = self.build()
        self.policy = replace(self.policy, revoked=True)
        self.assertFalse(candidate.prewrite_check(self.intent))
        self.policy = replace(self.policy, revoked=False, paused=True)
        self.assertFalse(candidate.prewrite_check(self.intent))

    def test_change_of_policy_revision_or_credential_blocks(self):
        candidate = self.build()
        self.policy = replace(self.policy, revision=5)
        self.assertFalse(candidate.prewrite_check(self.intent))
        self.policy = replace(self.policy, revision=4)
        self.credential = replace(self.credential,
                                  access_token="fabricated-ci-token" + "b" * 64)
        self.assertFalse(candidate.prewrite_check(self.intent))

    def test_lease_revoked_and_wrong_intent_denied(self):
        candidate = self.build()
        self.lease[0] = False
        self.assertFalse(candidate.prewrite_check(self.intent))
        self.lease[0] = True
        self.assertFalse(candidate.prewrite_check(
            replace(self.intent, calendar_id="other@group.calendar.google.com")))

    def test_expired_or_near_expiry_denied(self):
        self.credential = replace(
            self.credential, expires_at=self.now + timedelta(seconds=95))
        with self.assertRaises(V6GoogleBindingUnavailable):
            self.build()
        self.credential = replace(
            self.credential, expires_at=self.now + timedelta(minutes=20))
        candidate = self.build()
        self.policy = replace(
            self.policy, valid_until=self.now + timedelta(seconds=40))
        self.assertFalse(candidate.prewrite_check(self.intent))

    def test_write_scope_and_consent_mandatory(self):
        self.credential = replace(
            self.credential, granted_scopes=("calendar.events.readonly",))
        with self.assertRaises(V6GoogleBindingUnavailable):
            self.build()
        self.credential = replace(self.credential, granted_scopes=WRITE_SCOPES)
        self.policy = replace(self.policy, clinic_write_consented=False)
        with self.assertRaises(V6GoogleBindingUnavailable):
            self.build()
        self.policy = replace(self.policy, clinic_write_consented=True,
                              create_authorized=False)
        with self.assertRaises(V6GoogleBindingUnavailable):
            self.build()

    def test_revocation_after_remote_get_prevents_google_post(self):
        from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
            HttpResponse,
        )
        requests = []

        def fake_google(request):
            requests.append(request.method)
            if request.method == "GET":
                # Simulate a policy revocation during the real-world latency
                # between the lookup and the guarded first Google CREATE.
                self.policy = replace(self.policy, revoked=True)
                return HttpResponse(404)
            raise AssertionError("POST must be blocked after revocation")

        candidate = build_authorized_v6_google_candidate(
            operator_context=self.context, credential_vault=self.vault,
            policy_repository=self.repo, professional_id="doctor-ci",
            unit_id="unit-ci", expected_calendar_id=self.calendar,
            transport=fake_google, clock=lambda: self.now,
            private_prewrite_check=lambda intent: self.lease[0],
            enabled=True)
        result = candidate.attempt(self.intent)
        self.assertEqual(result.state, "rejected")
        self.assertEqual(requests, ["GET"])

    def test_existing_vault_failure_is_sanitized(self):
        self.vault.load_access_snapshot = lambda context: (
            (_ for _ in ()).throw(RuntimeError("synthetic-provider-secret")))
        with self.assertRaises(V6GoogleBindingUnavailable) as ctx:
            self.build()
        self.assertNotIn("secret", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
