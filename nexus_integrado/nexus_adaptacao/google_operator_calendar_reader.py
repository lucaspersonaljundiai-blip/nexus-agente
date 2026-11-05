"""Opt-in host composition, NOT a route or live integration.

The host must supply a current authoritative read-policy repository separately
from login/link permission. No such repository is created here. Injected loader
execution is explicit; there is no default HTTP transport, refresh, retry, cache,
grant persistence, availability inference or Calendar write.
"""
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .google_clinic_reader import ClinicGoogleReadGrant, read_scoped_google_busy
from .google_gate import CalendarScope
from .google_oauth_backend_http import VerifiedAccountBinding
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from .google_oauth_pg_storage import StoredGoogleReadCredential
from .google_readonly import CalendarReadOnlyError, CalendarProviderHTTPError, _PROVIDER_REASONS

_READ = 'https://www.googleapis.com/auth/calendar.events.readonly'


@dataclass(frozen=True, repr=False)
class CurrentCalendarReadPolicy:
    """Current trusted host repository record; constructing it grants nothing.

    permission_version must change on authorization, binding or pause changes.
    The host repository, never request JSON, owns every field and revocation.
    This read-only component cannot provision or approve these permissions.
    """
    operator_id: str
    clinic_id: str
    google_account: str = field(repr=False)
    scope: CalendarScope
    calendar_timezone: str
    permission_version: str
    valid_until: datetime
    read_authorized: bool = False
    clinic_consented: bool = False
    paused: bool = True
    revoked: bool = True

    def __repr__(self):
        return 'CurrentCalendarReadPolicy(<trusted repository record>)'


def _aware(value):
    if (type(value) is not datetime or value.tzinfo is None
            or value.utcoffset() is None):
        raise ValueError()
    return value


def _check_read_policy(context, current, now):
    if (type(current) is not CurrentCalendarReadPolicy
            or type(current.scope) is not CalendarScope
            or current.read_authorized is not True
            or current.clinic_consented is not True
            or current.paused is not False or current.revoked is not False
            or (current.operator_id, current.clinic_id,
                current.scope.calendar_id, current.google_account) !=
               (context.operator_id, context.clinic_id,
                context.calendar_id, context.expected_google_account)
            or type(current.permission_version) is not str
            or not 1 <= len(current.permission_version) <= 128
            or any(ord(c) < 33 or ord(c) > 126
                   for c in current.permission_version)
            or now >= _aware(current.valid_until)
            or now >= context.expires_at):
        raise ValueError()
    ZoneInfo(current.calendar_timezone)



class GoogleOperatorCalendarReader:
    """Recheck current session/policy around vault I/O and EVERY provider page.

    Trusted host dependencies must be bounded and read current state, not cached
    attestations. Rechecks are not a transactional lease: provider revocation can
    still race a request. Any detected change discards the entire snapshot.
    Enabling this object alone is not authorization or proof of connection.
    """
    def __init__(self, *, resolve_operator, load_read_policy, load_credential,
                 page_loader, clock, enabled=False, read_refresher=None):
        if read_refresher is not None:
            from .google_read_refresh_memory import MemoryReadRefresher
            if type(read_refresher) is not MemoryReadRefresher:
                raise ValueError('Explicit operator READ refresher required')
        if (type(resolve_operator) is not GoogleOAuthOperatorSessionResolver
                or any(not callable(dep) for dep in
                       (load_read_policy, load_credential, page_loader, clock))
                or type(enabled) is not bool):
            raise ValueError('Explicit trusted Calendar reader dependencies required')
        self._resolve = resolve_operator
        self._policy = load_read_policy
        self._credential = load_credential
        self._page = page_loader
        self._clock = clock
        self._enabled = enabled
        self._refresher = read_refresher

    def __repr__(self):
        return 'GoogleOperatorCalendarReader(<trusted dependencies>)'

    def check_read_authorization(self, environ):
        """Current policy snapshot for UI eligibility, not a grant or read.

        Only session/policy repositories are touched. No credential or provider
        access. A later read must independently repeat all authorization checks.
        """
        try:
            if not self._enabled:
                raise ValueError()
            before = _aware(self._clock())
            context = self._resolve(environ)
            policy = self._policy(context)
            now = _aware(self._clock())
            if now < before:
                raise ValueError()
            _check_read_policy(context, policy, now)
            return policy
        except Exception:
            raise CalendarReadOnlyError('Authorized Calendar read unavailable') from None

    def read(self, environ, *, period_start, period_end):
        """Return busy evidence only. No client-supplied clinic/scope/grant IDs."""
        stage = "input"
        try:
            if not self._enabled:
                raise ValueError()
            started = last_checked = _aware(self._clock())
            start, end = _aware(period_start), _aware(period_end)
            if not start < end or end - start > timedelta(days=46) or end <= started:
                raise ValueError()
            stage = "session"
            context = self._resolve(environ)
            stage = "policy"
            policy = self._policy(context)


            last_checked = _aware(self._clock())
            if last_checked < started:
                raise ValueError()
            _check_read_policy(context, policy, last_checked)
            def authorize_refresh():
                nonlocal last_checked
                current_context = self._resolve(environ)
                current_policy = self._policy(current_context)
                now = _aware(self._clock())
                if now < last_checked or current_context != context or current_policy != policy or end <= now:
                    raise ValueError()
                _check_read_policy(context,current_policy,now)
                last_checked = now
                return True

            stage = "vault"
            binding = VerifiedAccountBinding(context.clinic_id,context.calendar_id,context.expected_google_account)
            credential = (self._credential(binding) if self._refresher is None else
                          self._refresher.load(binding,authorize=authorize_refresh))
            if (type(credential) is not StoredGoogleReadCredential
                    or (credential.clinic_id, credential.calendar_id,
                        credential.google_account) !=
                       (context.clinic_id, context.calendar_id,
                        context.expected_google_account)
                    or credential.granted_scopes not in ((_READ,), (_READ, 'openid'))):
                raise ValueError()

            def recheck():
                nonlocal last_checked, stage
                stage = "session_recheck"
                current_context = self._resolve(environ)
                stage = "policy_recheck"
                current_policy = self._policy(current_context)
                stage = "authorization_recheck"
                now = _aware(self._clock())
                if (now < last_checked or current_context != context
                        or current_policy != policy
                        or now + timedelta(minutes=2) >= _aware(credential.expires_at)
                        or end <= now):
                    raise ValueError()
                _check_read_policy(context, current_policy, now)
                last_checked = now
                if self._refresher is not None:
                    self._refresher.check_current(binding,credential)
                    # Source I/O can overlap revocation; repeat session/policy
                    # after it as well, without allowing another token exchange.
                    authorize_refresh()
                return last_checked

            checked_at = recheck()
            # openid is identity evidence, not a broader Calendar permission.
            # Keep the existing Events reader's exclusive-read scope contract.
            stage = "grant"
            grant = ClinicGoogleReadGrant(
                clinic_id=context.clinic_id, calendar_ids=(context.calendar_id,),
                granted_scopes=(_READ,), expires_at=credential.expires_at,
                bearer_token=credential.access_token,
                clinic_consented_upstream=True, operator_authorized_upstream=True,
                integration_paused=False, calendar_scopes=(policy.scope,))

            def guarded_page(url, headers):
                nonlocal stage
                recheck()
                stage = "provider"
                page = self._page(url, headers)
                recheck()
                stage = "parser"
                return page

            stage = "parser"
            snapshot = read_scoped_google_busy(
                grant=grant, clinic_id=context.clinic_id, scope=policy.scope,
                period_start=start, period_end=end, now=checked_at,
                page_loader=guarded_page, calendar_timezone=policy.calendar_timezone)
            completed_at = recheck()
            stage = "freshness"
            snapshot.require_fresh(now=completed_at, max_age=timedelta(minutes=2))
            return snapshot
        except Exception as error:
            # Only fixed stages and an exact typed numeric HTTP status may leave here.
            allowed = {"input", "session", "policy", "vault", "session_recheck",
                       "policy_recheck", "authorization_recheck", "grant", "provider",
                       "parser", "freshness"}
            safe_stage = stage if type(stage) is str and stage in allowed else "unknown"
            code = error.http_status if type(error) is CalendarProviderHTTPError else 0
            code = code if type(code) is int and (code in (400,401,403,404,429) or 500 <= code <= 599) else 0
            reason = error.reason if type(error) is CalendarProviderHTTPError else "unknown"
            reason = reason if type(reason) is str and reason in _PROVIDER_REASONS else "unknown"
            try:
                logging.getLogger(__name__).warning(
                    "calendar_read_failed stage=%s http_status=%d reason=%s", safe_stage, code, reason)
            except Exception:
                pass
            # Dependency errors may contain credentials, cookies or patient data.
            # Never return empty busy/availability on a partial or failed read.
            raise CalendarReadOnlyError('Authorized Calendar read unavailable') from None

