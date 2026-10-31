"""Default-off, operator-session WRITE candidate factory; no authority is issued.

Each provider request rechecks current session, READ binding and existing WRITE
policy and vault. The journal owns occupancy/claim revalidation. These checks
are snapshots, not a lease on concurrent revocation or external effects.
"""
from contextlib import closing
from datetime import timedelta
from .calendar_write_candidate import CalendarWriteCandidate, TestCalendarGrant
from .family_calendar_provider_pg import FamilyCalendarProviderPG
from .family_calendar_read_composition import OperatorSnapshotReader
from .family_current_read_authority_pg import CurrentOperatorReadAuthority, _cookie_digest
from .google_oauth_write_vault_pg import PostgresWriteCredentialVault, StoredWriteCredentialSnapshot
from .google_write_policy_pg import PostgresWritePolicyRepository, CurrentWritePolicy
from .google_oauth_readonly_preflight import is_calendar_scope_profile


class OperatorWriteCandidateFactory:
    def __init__(self, *, provider, authority, snapshot_reader, policies, vault,
                 transport_factory, clock, enabled=False):
        if (enabled is not True or type(provider) is not FamilyCalendarProviderPG
                or getattr(provider, '_current_read_authority', None) is not authority
                or type(authority) is not CurrentOperatorReadAuthority
                or type(snapshot_reader) is not OperatorSnapshotReader
                or snapshot_reader._reader is not authority._reader
                or snapshot_reader._binding != authority._binding
                or _cookie_digest(snapshot_reader._environ) != authority._digest
                or type(policies) is not PostgresWritePolicyRepository
                or type(vault) is not PostgresWriteCredentialVault
                or policies._db._connect != provider.connect or vault._db._connect != provider.connect
                or policies._cipher is not authority._cipher or vault._cipher is not authority._cipher
                or policies._index != authority._index or vault._index != authority._index
                or not callable(transport_factory) or not callable(clock)):
            raise ValueError('Protected operator WRITE dependencies required')
        self._provider,self._authority,self._snapshot=provider,authority,snapshot_reader
        self._policies,self._vault,self._transport,self._clock=policies,vault,transport_factory,clock
        self._can_execute=lambda:True
        self._cancel_enabled=False
        self._reschedule_enabled=False

    def __repr__(self): return 'OperatorWriteCandidateFactory(<protected>)'

    def _current(self, binding):
        _,clinic,calendar,_,professional,unit=self._authority._binding
        intent=binding.intent
        if (intent.operation not in (('create',)+(('cancel',) if self._cancel_enabled else ())+
                                     (('reschedule',) if self._reschedule_enabled else ())) or
                (intent.clinic_id,intent.calendar_id,intent.professional_id,intent.unit_id)
                != (clinic,calendar,professional,unit)):
            raise PermissionError('Operator WRITE unavailable')
        return self.check_ready(operation=intent.operation)

    def check_ready(self, *, operation='create', require_execution=True):
        if (operation not in ('create','cancel','reschedule') or (operation=='cancel' and not self._cancel_enabled)
                or (operation=='reschedule' and not self._reschedule_enabled)):
            raise PermissionError('Operator WRITE unavailable')
        if require_execution and self._can_execute() is not True:raise PermissionError('Operator WRITE unavailable')
        operator,clinic,calendar,subject,professional,unit=self._authority._binding
        context=self._authority._reader._resolve(self._snapshot._environ)
        if context != self._authority._context:
            raise PermissionError('Operator WRITE unavailable')
        with self._provider.connect() as conn, closing(conn.cursor()) as cur:
            self._provider._config(cur,clinic)
        policy=self._policies.load_policy(context,professional_id=professional,unit_id=unit,
            **({'include_cancel':True} if operation=='cancel' else {'include_reschedule':True} if operation=='reschedule' else {}))
        credential=self._vault.load_access_snapshot(context)
        now=self._clock()
        if (type(policy) is not CurrentWritePolicy or type(credential) is not StoredWriteCredentialSnapshot
                or (policy.operator_id,policy.clinic_id,policy.calendar_id,policy.google_account,
                    policy.professional_id,policy.unit_id)!=(operator,clinic,calendar,subject,professional,unit)
                or (credential.operator_id,credential.clinic_id,credential.calendar_id,credential.google_account)
                   != (operator,clinic,calendar,subject)
                or policy.clinic_write_consented is not True
                or (policy.cancel_authorized if operation=='cancel' else policy.reschedule_authorized if operation=='reschedule' else policy.create_authorized) is not True
                or policy.paused is not False or policy.revoked is not False
                or policy.credential_ref != credential.credential_ref
                or not is_calendar_scope_profile(credential.granted_scopes,write=True)
                or now + timedelta(seconds=30) >= min(context.expires_at,policy.valid_until,credential.expires_at)
                or self._authority._reader._resolve(self._snapshot._environ) != context):
            raise PermissionError('Operator WRITE unavailable')
        return policy,credential

    def __call__(self, binding, prewrite):
        if not callable(prewrite):raise PermissionError('Operator WRITE unavailable')
        try:
            policy,credential=self._current(binding)
            i=binding.intent
            grant=TestCalendarGrant(i.clinic_id,i.calendar_id,i.professional_id,i.unit_id,
                min(self._authority._context.expires_at,policy.valid_until,credential.expires_at),
                credential.access_token,credential.granted_scopes,True)
            transport=self._transport(grant)
            if not callable(transport):raise ValueError()
            def guarded(request):
                p,c=self._current(binding)
                if (p != policy or c != credential or c.access_token != credential.access_token
                        or self._can_execute() is not True):
                    raise PermissionError('Operator WRITE unavailable')
                # The candidate already checked after GET. Repeat the locked
                # reservation/availability guard AFTER these custody reads,
                # immediately before this mutation transport invocation.
                if (i.operation,request.method) in (('reschedule','PATCH'),('cancel','DELETE')):
                    if prewrite(i) is not True or self._can_execute() is not True:
                        raise PermissionError('Change prewrite unavailable')
                return transport(request)
            return CalendarWriteCandidate(grant,transport=guarded,clock=self._clock,prewrite_check=prewrite)
        except Exception:
            raise PermissionError('Operator WRITE unavailable; reconcile privately') from None


def build_operator_write_pilot(*, provider, authority, snapshot_reader, policies, vault,
                               transport_factory, clock, enabled=False):
    """Explicitly mount the operator candidate into the existing journal/worker."""
    from .family_calendar_write_pg import FamilyCalendarWritePG
    from .family_calendar_pilot_composition import FamilyCalendarPilotComposition
    from .family_supervised_calendar_worker import SupervisedCalendarWorker
    factory=OperatorWriteCandidateFactory(provider=provider,authority=authority,
        snapshot_reader=snapshot_reader,policies=policies,vault=vault,
        transport_factory=transport_factory,clock=clock,enabled=enabled)
    adapter=FamilyCalendarWritePG(provider.connect,provider.write_authority,factory,enabled=True)
    composition=FamilyCalendarPilotComposition(calendar_provider=provider,calendar_adapter=adapter,enabled=True)
    return composition,SupervisedCalendarWorker(composition=composition,authority=authority,enabled=True)
