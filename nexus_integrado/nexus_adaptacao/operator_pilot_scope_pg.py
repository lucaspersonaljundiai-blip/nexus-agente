"""Protected read-only operator scope; never provisions or grants authority.

The independently approved encrypted record pins service/configuration. It is
not enough alone: caller must also verify the live operator session, READ/WRITE
policy, approved configuration and common occupancy in the same transaction.
"""
from dataclasses import dataclass,field
from datetime import datetime
import json,re
from .family_current_read_authority_pg import CurrentOperatorReadAuthority
from .google_oauth_pg_storage import _unique_object

_PURPOSE='operator-pilot-scope-v1'
_FIELDS=('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')

@dataclass(frozen=True,repr=False)
class OperatorPilotScope:
    operator_id:str
    clinic_id:str
    calendar_id:str
    google_account:str=field(repr=False)
    service_id:str
    professional_id:str
    unit_id:str
    source_ref:str
    config_revision:int
    config_digest:str
    max_age_seconds:int
    revision:int
    valid_until:datetime
    def __repr__(self):return 'OperatorPilotScope(<protected>)'

class PilotScopeUnavailable(PermissionError):pass

class OperatorPilotScopeRepository:
    def __init__(self, *, authority, service_id, clock, enabled=False):
        if (enabled is not True or type(authority) is not CurrentOperatorReadAuthority
                or type(service_id) is not str or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',service_id)
                or not callable(clock)):
            raise ValueError('Explicit protected operator scope required')
        self._authority,self._service,self._clock=authority,service_id,clock
    def __repr__(self):return 'OperatorPilotScopeRepository(<protected>)'
    def load_in_transaction(self,cur):
        try:
            authority=self._authority;operator,clinic,calendar,subject,professional,unit=authority._binding
            fields=dict(operator_id=operator,clinic_id=clinic,calendar_id=calendar,google_account=subject,
                service_id=self._service,professional_id=professional,unit_id=unit)
            locator=authority._store._index(_PURPOSE,[fields[k] for k in _FIELDS])
            cur.execute('SHOW transaction_isolation')
            if cur.fetchone()!=('read committed',):raise ValueError()
            cur.execute('''SELECT revision,valid_until,enabled,revoked,key_id,nonce,ciphertext
                FROM nexus_operator_pilot_scope_v1.scopes WHERE binding_hash=%s''',(locator,))
            row=cur.fetchone()
            cur.execute('SELECT CLOCK_TIMESTAMP()');observed=cur.fetchone()[0];now=self._clock()
            if (type(row) not in (tuple,list) or len(row)!=7 or type(row[0]) is not int or row[0]<1
                    or row[2] is not True or row[3] is not False
                    or any(type(t) is not datetime or t.tzinfo is None or t.utcoffset() is None for t in (row[1],observed,now))
                    or not observed<=now<min(row[1],authority._context.expires_at)):
                raise ValueError()
            plain=authority._cipher.open(_PURPOSE,locator,row[4:])
            if type(plain) is not bytes or len(plain)>16384:raise ValueError()
            data=json.loads(plain,object_pairs_hook=_unique_object)
            if (type(data) is not dict or set(data)!=set(_FIELDS)|{'source_ref','config_revision','config_digest','max_age_seconds'}
                    or any(data[k]!=v for k,v in fields.items())
                    or type(data['source_ref']) is not str or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',data['source_ref'])
                    or type(data['config_revision']) is not int or data['config_revision']<1
                    or type(data['config_digest']) is not str or not re.fullmatch('[0-9a-f]{64}',data['config_digest'])
                    or type(data['max_age_seconds']) is not int or not 1<=data['max_age_seconds']<=300):raise ValueError()
            return OperatorPilotScope(**data,revision=row[0],valid_until=row[1])
        except Exception:
            raise PilotScopeUnavailable('Operator scope unavailable') from None

class OperatorApprovedConfigurationRepository:
    """Re-read encrypted scope, WRITE policy and approved head on caller cursor.

    Authority records are current snapshots, not an atomic lease across a later
    external request. No network, commit, credential or provisioning occurs.
    """
    def __init__(self, *, scope_repository, enabled=False):
        if enabled is not True or type(scope_repository) is not OperatorPilotScopeRepository:
            raise ValueError('Explicit protected scope repository required')
        self._scope=scope_repository
    def __repr__(self):return 'OperatorApprovedConfigurationRepository(<protected>)'
    def load_configuration(self,cur,clinic):
        try:
            from .google_approved_service_config_pg import _decode_approved_row
            from .google_oauth_pg_storage import _digest
            from .google_create_booking import _label
            from .family_calendar_provider_pg import ApprovedConfiguration
            from .rules import ServiceProfile,Practitioner,Slot
            scope=self._scope.load_in_transaction(cur);authority=self._scope._authority
            if clinic!=scope.clinic_id:raise ValueError()
            binding=dict(clinic_id=scope.clinic_id,calendar_id=scope.calendar_id,service_id=scope.service_id,
                         professional_id=scope.professional_id,unit_id=scope.unit_id)
            locator=authority._store._index('approved-service-config-v1',[binding[k] for k in
                ('clinic_id','calendar_id','service_id','professional_id','unit_id')])
            cur.execute('''SELECT h.source_ref,h.revoked_at,h.revocation_ref,r.revision,
                r.config_digest,r.valid_from,r.valid_until,r.approved_at,r.supersedes_revision,
                r.key_id,r.nonce,r.ciphertext FROM nexus_approved_service_config_v1.heads h
                JOIN nexus_approved_service_config_v1.revisions r
                ON (r.binding_hash,r.revision)=(h.binding_hash,h.revision) WHERE h.binding_hash=%s''',(locator,))
            row=cur.fetchone();now=self._scope._clock()
            approved=_decode_approved_row(authority._store,row,binding,now,
                revision=scope.config_revision,digest=scope.config_digest)
            c=approved.content;s=c.scheduling_rules
            if (approved.source_ref!=scope.source_ref or s is None or c.buffer_before_seconds%60
                    or c.buffer_after_seconds%60 or not c.effective_from<=now<c.valid_until):raise ValueError()
            service=ServiceProfile(c.service_id,s.specialty,c.duration_minutes,s.required_resources,
                c.buffer_before_seconds//60,c.buffer_after_seconds//60,s.minimum_notice_minutes,
                s.first_visit_allowed,s.requires_human_approval)
            practitioner=Practitioner(c.professional_id,s.practitioner_specialties,
                s.practitioner_permitted_service_ids,s.practitioner_active)
            slots=tuple(Slot(x.slot_id,c.service_id,c.professional_id,c.unit_id,x.start,x.end,
                x.resource_ids,x.status,str(approved.revision)) for x in s.candidates)
            config=ApprovedConfiguration(clinic,scope.calendar_id,str(approved.revision),approved.source_ref,
                service,practitioner,c.unit_id,slots,scope.max_age_seconds)
            # Check the real session, principal, READ policy and credential on
            # this cursor, then current WRITE policy for this exact same binding.
            if authority(cur,config,authority._binding) is not True:raise ValueError()
            operator,clinic,calendar,subject,professional,unit=authority._binding
            fields=dict(operator_id=operator,clinic_id=clinic,calendar_id=calendar,google_account=subject,
                        professional_id=professional,unit_id=unit)
            wh=_digest(authority._index,'google-write-policy-binding-v1',list(fields.values()))
            cur.execute('''SELECT revision,valid_until,write_enrollment_authorized,clinic_write_consented,
                create_authorized,paused,revoked,refresh_authorized,key_id,nonce,ciphertext
                FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s''',(wh,))
            wr=cur.fetchone();now=self._scope._clock()
            if (type(wr) not in (tuple,list) or len(wr)!=11 or type(wr[0]) is not int or wr[0]<1
                    or any(type(x) is not bool for x in wr[2:8]) or wr[3:7]!=(True,True,False,False)
                    or now>=min(wr[1],scope.valid_until,authority._context.expires_at,c.valid_until)):
                raise ValueError()
            plain=authority._cipher.open('google-write-policy-v1',wh,wr[8:])
            data=json.loads(plain,object_pairs_hook=_unique_object)
            if (type(data) is not dict or set(data)!=set(fields)|{'policy_ref','consent_ref','credential_ref'}
                    or any(data[k]!=v for k,v in fields.items())
                    or any(not _label(value) for value in data.values()) or len(data['policy_ref'])>128
                    or not re.fullmatch('[0-9a-f]{64}',data['credential_ref'])):raise ValueError()
            # Snapshot changed/revoked during this operation => fail closed.
            if self._scope.load_in_transaction(cur)!=scope:raise ValueError()
            return config
        except Exception:
            raise PilotScopeUnavailable('Approved operator configuration unavailable') from None
    def authenticate_configuration(self,cur,config):
        try:return self.load_configuration(cur,config.clinic_id)==config
        except Exception:return False

def build_scoped_current_family_provider(*, scope_repository, snapshot_reader,
        occupancy_authority=None, enabled=False):
    """Attach the protected configuration reader to the existing session provider.

    By default the concrete common CREATE owner uses this same protected
    configuration repository. An explicit alternative remains a trusted host
    capability, never a request parameter. This function grants nothing and
    does not start a supervisor or establish a database connection.
    """
    from .family_calendar_read_composition import build_current_family_provider
    if enabled is not True or type(scope_repository) is not OperatorPilotScopeRepository:
        raise ValueError('Explicit protected operator scope required')
    authority=scope_repository._authority
    configs=OperatorApprovedConfigurationRepository(scope_repository=scope_repository,enabled=True)
    if occupancy_authority is None:
        from .pilot_shared_create_authority_pg import PilotSharedCreateAuthorityPG
        occupancy_authority=PilotSharedCreateAuthorityPG(configurations=configs,enabled=True)
    return build_current_family_provider(connect=authority._store._connect,
        load_configuration=configs.load_configuration,
        authenticate_configuration=configs.authenticate_configuration,
        current_read_authority=authority,occupancy_authority=occupancy_authority,
        snapshot_reader=snapshot_reader,binding=authority._binding,enabled=True)

@dataclass(frozen=True,repr=False)
class ProtectedPostPilotConfig:
    """Trusted constructor input, never decoded from HTTP or proof of authority.

    Runtime policies/consent still authorize each operation. Scope is pinned to
    the authenticated operator READ binding before any host is constructed.
    """
    clinic: str
    professional: str
    cancel_enabled: bool=False
    reschedule_enabled: bool=False
    briefing_enabled: bool=False
    briefing_delivery_enabled: bool=False
    preference_enabled: bool=False
    doctor_menu_enabled: bool=False
    history_enabled: bool=False
    history_report_enabled: bool=False
    briefing_doctor_digest: str=None
    doctor_menu_binding: object=None
    briefing_recipient_resolver: object=None
    briefing_transport: object=None
    briefing_digest_key: bytes=None

    def __repr__(self):return 'ProtectedPostPilotConfig(<protected>)'

    def host_options(self,clinic,professional):
        from .family_doctor_menu_pg import DoctorMenuBinding
        if (any(type(x) is not str or not x for x in (self.clinic,self.professional))
                or (self.clinic,self.professional)!=(clinic,professional)):
            raise ValueError('Post-pilot scope mismatch')
        flags=('cancel_enabled','reschedule_enabled','briefing_enabled','briefing_delivery_enabled',
               'preference_enabled','doctor_menu_enabled','history_enabled','history_report_enabled')
        if any(type(getattr(self,k)) is not bool for k in flags):raise ValueError('Explicit gates required')
        if (self.history_enabled and not self.doctor_menu_enabled
                or self.history_report_enabled and not self.history_enabled
                or self.briefing_delivery_enabled and not self.briefing_enabled):
            raise ValueError('Missing post-pilot prerequisite')
        b=self.doctor_menu_binding
        if self.doctor_menu_enabled:
            if (type(b) is not DoctorMenuBinding or (b.clinic,b.professional)!=(clinic,professional)
                    or type(b.contact_digest) is not str or not re.fullmatch('[0-9a-f]{64}',b.contact_digest)):
                raise ValueError('Scoped doctor binding required')
        elif b is not None:raise ValueError('Unused doctor binding')
        if self.briefing_enabled:
            if (type(self.briefing_doctor_digest) is not str
                    or not re.fullmatch('[0-9a-f]{64}',self.briefing_doctor_digest)):
                raise ValueError('Explicit briefing recipient required')
        elif self.briefing_doctor_digest is not None:raise ValueError('Unused briefing recipient')
        delivery=(self.briefing_recipient_resolver,self.briefing_transport,self.briefing_digest_key)
        if self.briefing_delivery_enabled:
            if (not callable(delivery[0]) or not callable(delivery[1])
                    or type(delivery[2]) is not bytes or len(delivery[2])<32):
                raise ValueError('Explicit delivery dependencies required')
            from .family_doctor_briefing_meta import DoctorMetaTemplateTransport,ProcessDoctorCustody
            if type(delivery[1]) is DoctorMetaTemplateTransport:
                owner=getattr(delivery[0],'__self__',None)
                if type(owner) is not ProcessDoctorCustody or delivery[1].custody is not owner:
                    raise ValueError('Bounded shared custody required')
        elif any(x is not None for x in delivery):raise ValueError('Unused delivery dependencies')
        return {k:getattr(self,k) for k in (*flags,'briefing_doctor_digest','doctor_menu_binding',
                'briefing_recipient_resolver','briefing_transport','briefing_digest_key')}


class ScopedOperatorHostBuilder:
    """Explicit control-route builder; all dependencies must already exist.

    The default common owner consumes the same protected configuration and
    session. Constructing this object does not activate the supervisor, create
    a scope record, migrate tables or establish permissions.
    """
    def __init__(self, *, runtime, reader, connect, cipher, index_key, clock,
                 service_id, occupancy_authority=None, policies, vault,
                 transport_factory, capacity, enabled=False, postpilot=None):
        from .google_integration_runtime import GoogleIntegrationRuntime
        from .google_operator_calendar_reader import GoogleOperatorCalendarReader
        from .google_oauth_pg_storage import EnvelopeCipher
        from .google_write_policy_pg import PostgresWritePolicyRepository
        from .google_oauth_write_vault_pg import PostgresWriteCredentialVault
        if (enabled is not True or type(runtime) is not GoogleIntegrationRuntime
                or type(reader) is not GoogleOperatorCalendarReader
                or type(cipher) is not EnvelopeCipher or type(index_key) is not bytes or len(index_key)!=32
                or type(policies) is not PostgresWritePolicyRepository
                or type(vault) is not PostgresWriteCredentialVault
                or not all(callable(x) for x in (connect,clock,transport_factory))
                or (occupancy_authority is not None and not callable(occupancy_authority))
                or type(service_id) is not str or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',service_id)
                or type(capacity) is not int or not 1<=capacity<=1000):
            raise ValueError('Explicit protected supervisor dependencies required')
        if postpilot is not None:
            if type(postpilot) is not ProtectedPostPilotConfig:raise ValueError('Protected configuration required')
            postpilot.host_options(postpilot.clinic,postpilot.professional)
        self._postpilot=postpilot
        self._runtime,self._reader,self._connect,self._cipher,self._index,self._clock=runtime,reader,connect,cipher,index_key,clock
        self._service,self._occupancy,self._policies,self._vault,self._transport,self._capacity=(
            service_id,occupancy_authority,policies,vault,transport_factory,capacity)

    def __repr__(self):return 'ScopedOperatorHostBuilder(<protected>)'

    def __call__(self,environ,context):
        from .family_calendar_read_composition import OperatorSnapshotReader
        from .family_supervised_host import create_operator_supervised_host
        if self._reader._resolve(environ)!=context:raise PermissionError('Operator unavailable')
        read=self._reader.check_read_authorization(environ)
        binding=(context.operator_id,context.clinic_id,context.calendar_id,context.expected_google_account,
                 read.scope.professional_id,read.scope.unit_id)
        options={} if self._postpilot is None else self._postpilot.host_options(context.clinic_id,read.scope.professional_id)
        authority=CurrentOperatorReadAuthority(reader=self._reader,environ=environ,binding=binding,
            connect=self._connect,cipher=self._cipher,index_key=self._index,clock=self._clock,enabled=True)
        snapshot=OperatorSnapshotReader(reader=self._reader,environ=environ,binding=binding,enabled=True)
        scope=OperatorPilotScopeRepository(authority=authority,service_id=self._service,clock=self._clock,enabled=True)
        provider=build_scoped_current_family_provider(scope_repository=scope,snapshot_reader=snapshot,
            occupancy_authority=self._occupancy,enabled=True)
        return create_operator_supervised_host(google_runtime=self._runtime,provider=provider,authority=authority,
            snapshot_reader=snapshot,policies=self._policies,vault=self._vault,
            transport_factory=self._transport,clock=self._clock,capacity=self._capacity,enabled=True,**options)
