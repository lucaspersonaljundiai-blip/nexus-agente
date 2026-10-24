"""Default-off CREATE verifier composing current protected policy + WRITE vault.

No admin approval, enrollment, credential issuance, route or deployment wiring.
Protected DB policy is authoritative only within its independently authenticated
administrator/ACL boundary; neither typed references nor constructors prove human
consent. The vault must have been populated through the trusted verified WRITE
exchange path. Durable enrollment-reference linkage remains a separate gap.
"""
from datetime import timedelta

from .google_create_booking import ConfirmedCreate,CurrentCreateAuthorization
from .google_oauth_backend_http import OperatorContext
from .google_oauth_write_exchange import WRITE_SCOPES,_aware
from .google_oauth_write_vault_pg import PostgresWriteCredentialVault,StoredWriteCredentialSnapshot
from .google_write_policy_pg import PostgresWritePolicyRepository,CurrentWritePolicy


class CreateAuthorizationRejected(PermissionError):pass


class GoogleCurrentCreateAuthorizationVerifier:
    """Fresh DB policy -> bound WRITE credential -> fresh identical DB policy.

    Requires actual reviewed repository/vault types, not caller-attested authority
    callbacks. Caller must supply a currently authenticated OperatorContext; the
    existing GoogleCreateBooking boundary re-resolves it before each verification.
    No callback here authenticates a browser or durably claims a booking. Current
    policy and session must be rechecked at use; snapshots are not a write lease.
    """
    def __init__(self,*,policy_repository,credential_vault,clock,enabled=False):
        if (type(policy_repository) is not PostgresWritePolicyRepository
                or type(credential_vault) is not PostgresWriteCredentialVault
                or not callable(clock) or type(enabled) is not bool):
            raise ValueError('Explicit current CREATE authorization dependencies required')
        self._policy,self._vault,self._clock,self._enabled=policy_repository,credential_vault,clock,enabled
    def __repr__(self):return 'GoogleCurrentCreateAuthorizationVerifier(<trusted dependencies>)'

    def __call__(self,context,command):
        try:
            if not self._enabled:raise ValueError()
            # Explicit dependency remains absent from main until independently
            # approved. Never load fixtures or fabricate fallback grant classes.
            from .calendar_write_candidate import WriteIntent,TestCalendarGrant,WRITE_SCOPE
            if (type(context) is not OperatorContext or type(command) is not ConfirmedCreate
                    or type(command.intent) is not WriteIntent):raise ValueError()
            intent=command.intent
            if (intent.operation!='create' or intent.expected_etag is not None
                    or (command.operator_id,intent.clinic_id,intent.calendar_id,command.google_account)!=
                       (context.operator_id,context.clinic_id,context.calendar_id,context.expected_google_account)):
                raise ValueError()
            started=_aware(self._clock())
            if started>=context.expires_at:raise ValueError()
            def current_policy():
                value=self._policy.load_policy(context,professional_id=intent.professional_id,unit_id=intent.unit_id)
                now=_aware(self._clock())
                if (type(value) is not CurrentWritePolicy or now<started
                        or now>=min(_aware(value.valid_until),context.expires_at)
                        or (value.operator_id,value.clinic_id,value.calendar_id,value.google_account,
                            value.professional_id,value.unit_id)!=(context.operator_id,context.clinic_id,
                            context.calendar_id,context.expected_google_account,intent.professional_id,intent.unit_id)
                        or value.create_authorized is not True or value.clinic_write_consented is not True
                        or value.paused is not False or value.revoked is not False):raise ValueError()
                # Enrollment permission is deliberately independent. Granting or
                # revoking permission to ENROLL cannot stand in for CREATE policy.
                return value,now
            policy,checked=current_policy()
            credential=self._vault.load_access_snapshot(context)
            if (type(credential) is not StoredWriteCredentialSnapshot
                    or credential.granted_scopes!=WRITE_SCOPES
                    or credential.credential_ref!=policy.credential_ref
                    or (credential.operator_id,credential.clinic_id,credential.calendar_id,credential.google_account)!=
                       (context.operator_id,context.clinic_id,context.calendar_id,context.expected_google_account)):
                raise ValueError()
            again,final=current_policy()
            if (again!=policy or final<checked
                    or final+timedelta(minutes=2)>=_aware(credential.expires_at)):
                raise ValueError()
            valid_until=min(policy.valid_until,context.expires_at,credential.expires_at)
            if final+timedelta(seconds=30)>=valid_until:raise ValueError()
            if WRITE_SCOPE!=WRITE_SCOPES[0]:raise ValueError()
            # openid is verified identity metadata, not an additional Calendar
            # operation. Retain PR64's exclusive calendar.events grant contract.
            grant=TestCalendarGrant(context.clinic_id,context.calendar_id,intent.professional_id,
                intent.unit_id,valid_until,credential.access_token,(WRITE_SCOPE,),True)
            return CurrentCreateAuthorization(grant,context.operator_id,context.expected_google_account,
                policy.policy_ref+':'+str(policy.revision),credential.credential_ref,policy.consent_ref,
                valid_until,True,True,False,False)
        except Exception:
            raise CreateAuthorizationRejected('Current CREATE authorization unavailable') from None
