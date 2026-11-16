"""V6 read-only busy evidence from the EXISTING encrypted Google READ vault.

This adapter does not create OAuth, determine appointment slots, choose a
professional, approve an offer, or write Google Calendar. A zero-blocker
snapshot is NOT authorization to offer an arbitrary slot. The private host
must validate its configured slot registry/rules independently before
V6PgOfferStore.issue_once. Tokens remain confined to the private process.
"""
from datetime import datetime, timedelta

from nexus_integrado.nexus_adaptacao.google_oauth_backend_http import (
    OperatorContext, VerifiedAccountBinding,
)
from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import (
    PostgresOAuthStorage, StoredGoogleReadCredential,
)
from nexus_integrado.nexus_adaptacao.google_oauth_readonly_preflight import (
    is_calendar_scope_profile,
)
from nexus_integrado.nexus_adaptacao.google_gate import CalendarScope
from nexus_integrado.nexus_adaptacao.google_clinic_reader import (
    ClinicGoogleReadGrant, read_scoped_google_busy,
)
from nexus_integrado.nexus_adaptacao.google_readonly import (
    GoogleBusySnapshot,
)


class V6GoogleReadUnavailable(PermissionError):
    """No secrets, provider bodies or patient details in errors."""


def read_v6_test_busy_from_existing_vault(
        *, operator_context, read_vault, expected_calendar_id,
        professional_id, unit_id, period_start, period_end, clock,
        private_read_authority, page_loader=None, enabled=False):
    """Read one allowed test calendar with READ-only OAuth, fail closed.

    A private, authenticated operator session and fresh independent authority
    are needed before and AFTER the provider GET. The bound clinic/calendar/
    Google-account credential must not rotate while the read is in progress.
    Snapshot only records BUSY data; future slot eligibility is not inferred.
    """
    if (enabled is not True
            or type(operator_context) is not OperatorContext
            or type(read_vault) is not PostgresOAuthStorage
            or type(expected_calendar_id) is not str
            or operator_context.calendar_id != expected_calendar_id
            or expected_calendar_id.lower() in (
                "primary", "default", "personal", "principal")
            or not all(callable(x) for x in (
                clock, private_read_authority))
            or page_loader is not None and not callable(page_loader)):
        raise V6GoogleReadUnavailable("V6 Google read unavailable")
    try:
        now = clock()
        if (type(now) is not datetime or now.tzinfo is None
                or now.utcoffset() is None
                or type(period_start) is not datetime
                or type(period_end) is not datetime
                or any(t.tzinfo is None or t.utcoffset() is None
                       for t in (period_start, period_end))
                or not now < operator_context.expires_at
                or not now < period_start < period_end
                or period_end - period_start > timedelta(days=46)
                or private_read_authority(
                    operator_context, expected_calendar_id,
                    professional_id, unit_id) is not True):
            raise ValueError("Read authority unavailable")
        context = operator_context
        binding = VerifiedAccountBinding(
            context.clinic_id, expected_calendar_id,
            context.expected_google_account)
        credential = read_vault.load_read_credential(binding)
        if (type(credential) is not StoredGoogleReadCredential
                or (credential.clinic_id, credential.calendar_id,
                    credential.google_account) != (
                    context.clinic_id, expected_calendar_id,
                    context.expected_google_account)
                or not is_calendar_scope_profile(
                    credential.granted_scopes, write=False)
                or now + timedelta(minutes=2) >= credential.expires_at
                or credential.expires_at > context.expires_at +
                        timedelta(days=365)):
            raise ValueError("Missing scoped READ grant")
        scope = CalendarScope(
            expected_calendar_id, professional_id, unit_id)
        grant = ClinicGoogleReadGrant(
            context.clinic_id, (expected_calendar_id,),
            credential.granted_scopes, credential.expires_at,
            credential.access_token, clinic_consented_upstream=True,
            operator_authorized_upstream=True, integration_paused=False,
            calendar_scopes=(scope,))
        evidence = read_scoped_google_busy(
            grant=grant, clinic_id=context.clinic_id, scope=scope,
            period_start=period_start, period_end=period_end, now=now,
            page_loader=page_loader,
            calendar_timezone="America/Sao_Paulo")
        checked = clock()
        refreshed = read_vault.load_read_credential(binding)
        if (type(evidence) is not GoogleBusySnapshot
                or evidence.calendar_id != expected_calendar_id
                or evidence.professional_id != professional_id
                or evidence.unit_id != unit_id
                or type(checked) is not datetime or checked.tzinfo is None
                or checked.utcoffset() is None
                or not now <= checked < min(
                    context.expires_at, credential.expires_at)
                or checked-now > timedelta(minutes=2)
                or type(refreshed) is not StoredGoogleReadCredential
                or refreshed != credential
                or refreshed.access_token != credential.access_token
                or private_read_authority(
                    context, expected_calendar_id,
                    professional_id, unit_id) is not True):
            raise ValueError("Current READ evidence unavailable")
        evidence.require_fresh(now=checked, max_age=timedelta(minutes=2))
        return evidence
    except Exception:
        raise V6GoogleReadUnavailable("V6 Google read unavailable") from None
