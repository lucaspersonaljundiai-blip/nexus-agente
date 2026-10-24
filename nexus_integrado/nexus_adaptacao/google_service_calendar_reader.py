"""Prepared default-off SERVICE Calendar busy reader, no host route/transport.

No cookie, OperatorContext or human impersonation. The legacy low-level
operator_authorized_upstream flag means CURRENT sponsor-policy authorization,
not an active human login; an additional actual DB service delegation is always
required by the exact credential reader. Caller selectors only narrow protected
rows, never assert authority. No token refresh, WRITE or clinical slot inference.

The explicit trusted page loader must perform bounded GET-only provider reads,
redact credentials, and never retry ambiguously. There is no default networking.
Repeated authority snapshots are not a revocation lease: concurrent changes can
race a provider request, but any detected change discards ALL returned evidence.
"""
from datetime import timedelta,timezone
from .google_clinic_reader import ClinicGoogleReadGrant,read_scoped_google_busy
from .google_readonly import CalendarReadOnlyError
from .google_service_read_credential import (
    GoogleServiceReadCredentialReader,ServiceReadCredentialSnapshot,_READ)
from .google_service_delegation_pg import _aware


class GoogleServiceCalendarReader:
    def __init__(self,*,credentials,page_loader,clock,enabled=False):
        if (type(credentials) is not GoogleServiceReadCredentialReader
                or not callable(page_loader) or not callable(clock) or type(enabled) is not bool):
            raise ValueError('Explicit service Calendar reader dependencies required')
        self._credentials,self._page,self._clock=credentials,page_loader,clock
        self._enabled=enabled
    def __repr__(self):return 'GoogleServiceCalendarReader(<protected service custody>)'

    def read(self,*,sponsor_operator_id,clinic_id,calendar_id,google_account,
             service_id,professional_id,unit_id,credential_ref,period_start,period_end):
        try:
            if not self._enabled:raise ValueError()
            checked=_aware(self._clock()).astimezone(timezone.utc)
            start=_aware(period_start).astimezone(timezone.utc)
            end=_aware(period_end).astimezone(timezone.utc)
            if not start<end or end-start>timedelta(days=46) or end<=checked:raise ValueError()
            scope=dict(sponsor_operator_id=sponsor_operator_id,clinic_id=clinic_id,
                calendar_id=calendar_id,google_account=google_account,service_id=service_id,
                professional_id=professional_id,unit_id=unit_id,credential_ref=credential_ref)
            credential=self._credentials.read(**scope)
            if type(credential) is not ServiceReadCredentialSnapshot:raise ValueError()

            def recheck():
                nonlocal checked
                current=self._credentials.read(**scope)
                now=_aware(self._clock()).astimezone(timezone.utc)
                if (type(current) is not ServiceReadCredentialSnapshot or current!=credential
                        or current.access_token!=credential.access_token
                        or now<checked or end<=now
                        or now<credential.delegation.valid_from
                        or now>=min(credential.delegation.valid_until,credential.policy.valid_until)
                        or now+timedelta(minutes=2)>=credential.expires_at):raise ValueError()
                checked=now
                return now

            checked_at=recheck()
            policy=credential.policy
            grant=ClinicGoogleReadGrant(clinic_id=clinic_id,calendar_ids=(calendar_id,),
                granted_scopes=(_READ,),expires_at=credential.expires_at,
                bearer_token=credential.access_token,clinic_consented_upstream=True,
                operator_authorized_upstream=True,integration_paused=False,calendar_scopes=(policy.scope,))
            def guarded_page(url,headers):
                recheck()
                result=self._page(url,headers)
                recheck()
                return result
            result=read_scoped_google_busy(grant=grant,clinic_id=clinic_id,scope=policy.scope,
                period_start=start,period_end=end,now=checked_at,page_loader=guarded_page,
                calendar_timezone=policy.calendar_timezone)
            result.require_fresh(now=recheck(),max_age=timedelta(minutes=2))
            return result
        except Exception:
            raise CalendarReadOnlyError('Service Calendar read unavailable') from None
