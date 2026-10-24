"""Prepared default-off SERVICE CREATE credential snapshot, not a write grant.

No OperatorContext, login impersonation, provider mutation, token refresh or
CurrentCreateAuthorization/TestCalendarGrant issuance. Exact existing WRITE
operator/account provenance is decrypted from its isolated vault; professional,
unit, service and current permission are supplied by protected policy/delegation.
Enrollment-only or refresh-only permission never authorizes this composition.

Every policy/vault connection checks actual DB principal and fixed source read
custody before/after SELECT. Shared DSN is SERVICE-wide identity, not worker
isolation. Trusted DBA/no SECURITY DEFINER escape, authenticated bounded fresh
connections and separately approved roles/consent remain prerequisites. Repeated
snapshots are not a lease; eventual CREATE execution needs its own reviewed
patient confirmation, owner/fence, occupancy and immediately current checks.
"""
from dataclasses import dataclass,field
from datetime import datetime,timedelta
from .google_service_delegation_pg import (
    PostgresDatabaseServiceDelegationReader,CurrentDatabaseServiceDelegation,_aware)
from .google_write_policy_pg import PostgresWritePolicyRepository,CurrentWritePolicy
from .google_oauth_write_vault_pg import PostgresWriteCredentialVault,StoredWriteCredentialSnapshot
from .google_oauth_write_exchange import WRITE_SCOPES

class ServiceWriteCredentialUnavailable(PermissionError):pass

@dataclass(frozen=True,repr=False)
class ServiceWriteCredentialSnapshot:
    delegation: CurrentDatabaseServiceDelegation = field(repr=False)
    policy: CurrentWritePolicy = field(repr=False)
    access_token: str = field(repr=False,compare=False)
    expires_at: datetime
    credential_ref: str = field(repr=False)
    granted_scopes: tuple[str,...]
    def __repr__(self):return 'ServiceWriteCredentialSnapshot(<redacted>, provider_grant_issued=False)'


class GoogleServiceWriteCredentialReader:
    def __init__(self,*,delegations,policies,vault,clock,enabled=False):
        if (type(delegations) is not PostgresDatabaseServiceDelegationReader
                or type(policies) is not PostgresWritePolicyRepository
                or type(vault) is not PostgresWriteCredentialVault
                or not callable(clock) or type(enabled) is not bool):
            raise ValueError('Explicit service WRITE custody required')
        if (delegations._store._connect!=vault._db._connect
                or policies._db._connect!=vault._db._connect
                or delegations._store._cipher is not vault._cipher
                or policies._cipher is not vault._cipher
                or delegations._store._index_key!=vault._index or policies._index!=vault._index):
            raise ValueError('Shared service WRITE custody required')
        self._delegations,self._policies,self._vault=delegations,policies,vault
        self._clock,self._enabled=clock,enabled
    def __repr__(self):return 'GoogleServiceWriteCredentialReader(<protected custody>)'

    def read(self,*,sponsor_operator_id,clinic_id,calendar_id,google_account,
             service_id,professional_id,unit_id,credential_ref):
        try:
            if not self._enabled:raise ValueError()
            checked=_aware(self._clock())
            scope=dict(sponsor_operator_id=sponsor_operator_id,clinic_id=clinic_id,
                calendar_id=calendar_id,google_account=google_account,service_id=service_id,
                professional_id=professional_id,unit_id=unit_id,purpose='calendar_create',credential_ref=credential_ref)
            delegation=self._delegations.read(**scope)
            principal={key:getattr(delegation,key) for key in
                       ('database_oid','database_name','role_oid','role_name')}
            binding=dict(operator_id=sponsor_operator_id,clinic_id=clinic_id,
                         calendar_id=calendar_id,google_account=google_account)
            policy_binding=binding|dict(professional_id=professional_id,unit_id=unit_id)
            def policy():
                result=self._policies._load_binding(policy_binding,delegation.valid_until,
                                                   expected_principal=principal)
                if (result.clinic_write_consented is not True or result.create_authorized is not True
                        or result.paused is not False or result.revoked is not False
                        or result.credential_ref!=credential_ref):raise ValueError()
                return result
            first=policy()
            def credential():
                result=self._vault._load_access_binding(binding,min(first.valid_until,delegation.valid_until),
                                                       expected_principal=principal)
                if (type(result) is not StoredWriteCredentialSnapshot or result.granted_scopes!=WRITE_SCOPES
                        or result.credential_ref!=credential_ref
                        or (result.operator_id,result.clinic_id,result.calendar_id,result.google_account)!=
                           (sponsor_operator_id,clinic_id,calendar_id,google_account)):raise ValueError()
                return result
            initial=credential()
            def check_time():
                nonlocal checked
                now=_aware(self._clock())
                if (now<checked or now<delegation.valid_from
                        or now>=min(delegation.valid_until,first.valid_until)
                        or now+timedelta(minutes=2)>=initial.expires_at):raise ValueError()
                checked=now
            check_time()
            if policy()!=first or self._delegations.read(**scope)!=delegation:raise ValueError()
            final=credential()
            if final!=initial or final.access_token!=initial.access_token:raise ValueError()
            check_time()
            return ServiceWriteCredentialSnapshot(delegation,first,initial.access_token,
                initial.expires_at,initial.credential_ref,initial.granted_scopes)
        except Exception:
            raise ServiceWriteCredentialUnavailable('Service WRITE credential unavailable') from None
