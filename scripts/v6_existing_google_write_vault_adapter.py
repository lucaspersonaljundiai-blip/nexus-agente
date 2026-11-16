"""V6 adapter to the EXISTING encrypted Google WRITE vault and policy.

No new OAuth, token storage, network or provider calls at construction.
Only a currently authenticated OperatorContext from the private login service
may bind an access-only vault snapshot to a fresh, positive clinic policy.
Even a successful assembly is NOT standalone consent: the existing provider
candidate plus the private V6 prewrite/lease checks remain mandatory on
EVERY CREATE.  This never reads tokens from env, chat or public callbacks.
"""
from datetime import datetime, timedelta
from typing import Callable

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, TestCalendarGrant,
)
from nexus_integrado.nexus_adaptacao.google_oauth_backend_http import (
    OperatorContext,
)
from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import (
    PostgresWriteCredentialVault, StoredWriteCredentialSnapshot,
)
from nexus_integrado.nexus_adaptacao.google_write_policy_pg import (
    PostgresWritePolicyRepository, CurrentWritePolicy,
)
from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import (
    WRITE_SCOPES,
)


class V6GoogleBindingUnavailable(PermissionError):
    """Sanitized denial: never include tokens, account or SQL error text."""


def _bound_fresh(context, policy, credential, *, professional_id, unit_id,
                 expected_calendar_id, clock):
    """Both database snapshots MUST refer to the same current test binding."""
    try:
        now = clock()
        if (type(context) is not OperatorContext
                or type(policy) is not CurrentWritePolicy
                or type(credential) is not StoredWriteCredentialSnapshot
                or type(now) is not datetime or now.tzinfo is None
                or now.utcoffset() is None
                or type(expected_calendar_id) is not str
                or not 1 <= len(expected_calendar_id) <= 250
                or expected_calendar_id.strip().lower() in
                    ("primary", "default", "personal", "principal")
                or any(ord(ch) < 33 or ord(ch) > 126
                       for ch in expected_calendar_id)
                or type(professional_id) is not str or not professional_id
                or type(unit_id) is not str or not unit_id
                or policy.revision < 1):
            return False
        expected = (context.operator_id, context.clinic_id,
                    expected_calendar_id, context.expected_google_account)
        if (tuple(getattr(policy, k) for k in (
                "operator_id", "clinic_id", "calendar_id",
                "google_account")) != expected
                or tuple(getattr(credential, k) for k in (
                    "operator_id", "clinic_id", "calendar_id",
                    "google_account")) != expected):
            return False
        if (policy.professional_id != professional_id
                or policy.unit_id != unit_id
                or credential.credential_ref != policy.credential_ref
                or not policy.policy_ref or not policy.consent_ref
                or policy.create_authorized is not True
                or policy.write_enrollment_authorized is not True
                or policy.clinic_write_consented is not True
                or policy.paused is not False or policy.revoked is not False
                or type(credential.granted_scopes) is not tuple
                or credential.granted_scopes != WRITE_SCOPES):
            return False
        if (any(type(t) is not datetime or t.tzinfo is None
                or t.utcoffset() is None for t in (
                    context.expires_at, policy.valid_until,
                    credential.expires_at))
                or now + timedelta(minutes=2) >= min(
                    context.expires_at, policy.valid_until,
                    credential.expires_at)
                or type(credential.access_token) is not str
                or not 20 <= len(credential.access_token) <= 8192
                or any(ord(c) < 33 or ord(c) > 126
                       for c in credential.access_token)):
            return False
        return True
    except Exception:
        return False


def build_authorized_v6_google_candidate(
        *, operator_context, credential_vault, policy_repository,
        professional_id, unit_id, expected_calendar_id,
        transport=None, clock=None, private_prewrite_check=None,
        enable_google_https_transport=False, enabled=False):
    """Bind an already enrolled backend grant; never obtain OAuth by bypass.

    An in-flight provider operation must also hold V6's durable PostgreSQL
    provider lease. The host-injected private_prewrite_check must revalidate
    operator, professional and lease rights. The candidate re-loads the
    existing clinic policy and vault *before each provider write*; a revoked
    grant, new policy revision or changed credential reference denies it.
    """
    if (enabled is not True
            or type(operator_context) is not OperatorContext
            or type(credential_vault) is not PostgresWriteCredentialVault
            or type(policy_repository) is not PostgresWritePolicyRepository
            or not all(callable(x) for x in (
                clock, private_prewrite_check))
            or type(enable_google_https_transport) is not bool
            or not (
                (enable_google_https_transport is False and callable(transport))
                or (enable_google_https_transport is True and transport is None)
            )):
        raise V6GoogleBindingUnavailable("V6 Google enrollment unavailable")
    try:
        policy = policy_repository.load_policy(
            operator_context, professional_id=professional_id,
            unit_id=unit_id)
        credential = credential_vault.load_access_snapshot(operator_context)
        if not _bound_fresh(
                operator_context, policy, credential,
                professional_id=professional_id, unit_id=unit_id,
                expected_calendar_id=expected_calendar_id, clock=clock):
            raise ValueError("Binding unavailable")
        original_revision = policy.revision
        original_reference = credential.credential_ref

        def recheck(intent):
            try:
                if (intent.operation != "create"
                        or (intent.clinic_id, intent.calendar_id,
                            intent.professional_id, intent.unit_id) != (
                            operator_context.clinic_id, expected_calendar_id,
                            professional_id, unit_id)):
                    return False
                current_policy = policy_repository.load_policy(
                    operator_context, professional_id=professional_id,
                    unit_id=unit_id)
                current_credential = credential_vault.load_access_snapshot(
                    operator_context)
                return (
                    _bound_fresh(
                        operator_context, current_policy, current_credential,
                        professional_id=professional_id, unit_id=unit_id,
                        expected_calendar_id=expected_calendar_id,
                        clock=clock)
                    and current_policy.revision == original_revision
                    and current_credential.credential_ref == original_reference
                    and current_credential.access_token ==
                        credential.access_token
                    and private_prewrite_check(intent) is True
                )
            except Exception:
                return False

        grant = TestCalendarGrant(
            operator_context.clinic_id, expected_calendar_id,
            professional_id, unit_id,
            min(operator_context.expires_at, policy.valid_until,
                credential.expires_at), credential.access_token,
            WRITE_SCOPES, enabled=True)
        if enable_google_https_transport is True:
            # Explicitly opt into the pinned HTTPS-only transport. It is
            # constructed with the SAME verified in-memory token as the
            # candidate: never read env, copy a secret or accept a URL from
            # the public request. It makes NO network call at construction.
            from .v6_google_https_transport import V6GoogleHTTPSClient
            transport = V6GoogleHTTPSClient(
                calendar_id=expected_calendar_id,
                bearer_token=credential.access_token, enabled=True)
        return CalendarWriteCandidate(
            grant, transport=transport, clock=clock,
            prewrite_check=recheck)
    except Exception:
        raise V6GoogleBindingUnavailable(
            "V6 Google enrollment unavailable") from None
