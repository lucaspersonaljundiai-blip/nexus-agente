"""Explicit default-off bootstrap. No environment lookup or import-time I/O.

Consumers retain the entire profile authenticated by the vault, including OIDC.
"""
from contextlib import closing
from copy import deepcopy
import re


def _read_grant(reader,scope,pinned_delegation,clock):
    from datetime import timedelta
    from nexus_adaptacao.google_service_read_credential import ServiceReadCredentialSnapshot
    from nexus_adaptacao.google_operator_calendar_reader import CurrentCalendarReadPolicy,_aware
    from nexus_adaptacao.google_clinic_reader import ClinicGoogleReadGrant
    from nexus_adaptacao.google_oauth_readonly_preflight import is_calendar_scope_profile
    credential=reader.read(**scope)
    if (type(credential) is not ServiceReadCredentialSnapshot
            or credential.delegation!=pinned_delegation
            or pinned_delegation.purpose!='calendar_read'
            or credential.read_envelope_ref!=scope['credential_ref']
            or not is_calendar_scope_profile(credential.granted_scopes)):
        raise PermissionError('Current READ custody/profile differs')
    policy=credential.policy
    if (type(policy) is not CurrentCalendarReadPolicy
            or (policy.operator_id,policy.clinic_id,policy.google_account,
                policy.scope.calendar_id,policy.scope.professional_id,policy.scope.unit_id)!=(
                scope['sponsor_operator_id'],scope['clinic_id'],scope['google_account'],
                scope['calendar_id'],scope['professional_id'],scope['unit_id'])
            or policy.read_authorized is not True or policy.clinic_consented is not True
            or policy.paused is not False or policy.revoked is not False):
        raise PermissionError('Current READ policy binding differs')
    now=_aware(clock())
    expiry=min(_aware(credential.expires_at),_aware(policy.valid_until),_aware(pinned_delegation.valid_until))
    if not _aware(pinned_delegation.valid_from)<=now or now+timedelta(minutes=2)>=expiry:
        raise PermissionError('READ authorization expired or near expiry')
    return ClinicGoogleReadGrant(scope['clinic_id'],(scope['calendar_id'],),
        credential.granted_scopes,expiry,credential.access_token,
        policy.clinic_consented,policy.read_authorized,policy.paused,(policy.scope,))


def _configuration(snapshot,max_age_seconds):
    from nexus_adaptacao.family_calendar_provider_pg import ApprovedConfiguration
    from nexus_adaptacao.rules import ServiceProfile,Practitioner,Slot
    c=snapshot.content;s=c.scheduling_rules
    if s is None or c.buffer_before_seconds%60 or c.buffer_after_seconds%60:
        raise ValueError('Explicit scheduling with exact whole-minute buffers required')
    service=ServiceProfile(c.service_id,s.specialty,c.duration_minutes,s.required_resources,
        c.buffer_before_seconds//60,c.buffer_after_seconds//60,s.minimum_notice_minutes,
        s.first_visit_allowed,s.requires_human_approval)
    practitioner=Practitioner(c.professional_id,s.practitioner_specialties,
        s.practitioner_permitted_service_ids,s.practitioner_active)
    revision=str(snapshot.revision)
    slots=tuple(Slot(x.slot_id,c.service_id,c.professional_id,c.unit_id,x.start,x.end,
        x.resource_ids,x.status,revision) for x in s.candidates)
    return ApprovedConfiguration(snapshot.clinic_id,snapshot.calendar_id,revision,
        snapshot.source_ref,service,practitioner,c.unit_id,slots,max_age_seconds)


def build_runtime_factory(*,connect,cipher,index_key,clock,app_secret,clinic_phone_ids,
        routing_revision,read_scope,write_scope,pins,ingest_options,max_age_seconds,
        sender_environment=None,enabled=False):
    """Bootstrap passes protected values; dictionaries are not authorization.

    Every invocation uses concrete readers to prove current DB delegation, ACL,
    approval pins and vault custody. No grants are provisioned here.
    """
    if type(enabled) is not bool:raise ValueError('Explicit mode required')
    read_scope,write_scope,pins,ingest_options=map(deepcopy,(read_scope,write_scope,pins,ingest_options))
    clinic_phone_ids=deepcopy(clinic_phone_ids)
    sender_environment=deepcopy(sender_environment)
    expected={'sponsor_operator_id','clinic_id','calendar_id','google_account','service_id',
              'professional_id','unit_id','credential_ref'}
    if set(read_scope)!=expected or set(write_scope)!=expected:
        raise ValueError('Exact administrative scope required')
    if any(read_scope[k]!=write_scope[k] for k in expected-{'credential_ref'}):
        raise ValueError('Read/write administrative bindings differ')
    if set(pins)!={'expected_source_ref','expected_revision','expected_config_digest'}:
        raise ValueError('All approval pins required')
    if read_scope['clinic_id']!=ingest_options['clinic_id']:
        raise ValueError('Ingress/configuration clinic differs')
    def factory():
        if not enabled:raise PermissionError('Host disabled')
        # Lazy real imports; missing crypto is a real startup failure, never stubbed.
        from nexus_adaptacao.meta_authenticated_ingress_pg import PostgresAuthenticatedMetaIngress
        from nexus_adaptacao.google_service_delegation_pg import PostgresDatabaseServiceDelegationReader
        from nexus_adaptacao.google_service_approved_config_pg import GoogleServiceApprovedConfigReader
        from nexus_adaptacao.google_service_write_credential import GoogleServiceWriteCredentialReader
        from nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
        from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
        from nexus_adaptacao.google_service_read_credential import GoogleServiceReadCredentialReader
        from nexus_adaptacao.google_calendar_read_policy_pg import PostgresCalendarReadPolicyRepository
        from nexus_adaptacao.google_oauth_pg_storage import PostgresOAuthStorage
        from nexus_adaptacao.google_shared_occupancy_projection import read_create_occupancy_in_transaction
        from nexus_adaptacao.calendar_write_candidate import TestCalendarGrant,WRITE_SCOPE
        from nexus_adaptacao.google_oauth_readonly_preflight import is_calendar_scope_profile
        from test_participant_create_pg import TestParticipantCreateProducer
        from pilot_entry import build_family_runtime
        delegation=PostgresDatabaseServiceDelegationReader(connect=connect,cipher=cipher,
            index_key=index_key,clock=clock,enabled=True)
        configs=GoogleServiceApprovedConfigReader(delegation_reader=delegation,enabled=True)
        read_pin=delegation.read(**read_scope,purpose='calendar_read')
        write_pin=delegation.read(**write_scope,purpose='calendar_create')
        initial=configs.load_pinned(**read_scope,**pins)
        ingress=PostgresAuthenticatedMetaIngress(connect=connect,cipher=cipher,index_key=index_key,
            app_secret=app_secret,clinic_phone_ids=clinic_phone_ids,routing_revision=routing_revision,
            clock=clock,enabled=True)
        producer=TestParticipantCreateProducer(ingress=ingress,configurations=configs,
            delegation=read_pin,execution_delegation=write_pin,enabled=True)
        credentials=GoogleServiceWriteCredentialReader(delegations=delegation,
            policies=PostgresWritePolicyRepository(connect,cipher,index_key=index_key,clock=clock),
            vault=PostgresWriteCredentialVault(connect,cipher,index_key=index_key,clock=clock),
            clock=clock,enabled=True)
        read_credentials=GoogleServiceReadCredentialReader(delegations=delegation,
            policies=PostgresCalendarReadPolicyRepository(connect,cipher,index_key=index_key,clock=clock),
            vault=PostgresOAuthStorage(connect,cipher,index_key=index_key,clock=clock,identity_profile_enabled=True),
            clock=clock,enabled=True)
        def load(cur,clinic):
            if clinic!=read_scope['clinic_id']:raise ValueError('Wrong clinic')
            read_create_occupancy_in_transaction(cur,clinic_id=clinic,
                professional_id=read_scope['professional_id'],enabled=True)
            current=configs.revalidate_pinned_in_transaction(cur,expected_delegation=read_pin,**pins)
            if current!=initial:raise ValueError('Approved configuration changed')
            return _configuration(current,max_age_seconds)
        def authenticate(cur,config):return config==load(cur,config.clinic_id)
        def grant(binding):
            # Candidate is constructed only after journal claimed+committed.
            # Independent persisted owner proof, never authorization from binding alone.
            with runtime.provider.authority(binding.intent.clinic_id,binding.contact_digest) as owner:
                with connect() as conn,closing(conn.cursor()) as cur:
                    owner.begin(cur);owner.proof(cur,binding,'check')
            credential=credentials.read(**write_scope)
            if credential.delegation!=write_pin:raise PermissionError('Write delegation changed')
            if not is_calendar_scope_profile(credential.granted_scopes,write=True):
                raise PermissionError('Unsupported authenticated write scope profile')
            return TestCalendarGrant(binding.intent.clinic_id,binding.intent.calendar_id,
                binding.intent.professional_id,binding.intent.unit_id,
                min(credential.expires_at,credential.policy.valid_until,write_pin.valid_until),
                credential.access_token,credential.granted_scopes,True)
        runtime=build_family_runtime(producer=producer,load_configuration=load,
            authenticate_configuration=authenticate,grant_for_binding=grant,clock=clock,
            ingest_options=ingest_options,sender_environment=sender_environment,enabled=True,
            read_grant_factory=lambda:_read_grant(read_credentials,read_scope,read_pin,clock))
        return runtime
    return factory


def _recipient(runtime,event_digest):
    """Read only the exact sealed receipt; never accept a supplied recipient."""
    authority=runtime.provider.authority
    with runtime.provider.connect() as conn,closing(conn.cursor()) as cur:
        receipt=authority._open(cur,runtime.options['clinic_id'],event=event_digest)
        cur.execute('SELECT sender_digest FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s',
            (runtime.options['clinic_id'],event_digest))
        if cur.fetchone()!=(receipt['contact_digest'],) or receipt['event']['kind']!='message':
            raise PermissionError('Committed event and protected recipient differ')
    return receipt['event']['sender']


def run_once(*,runtime_factory,event_digest,send=False):
    """Explicit operator/executor invocation over the existing event/outbox.

    Does not create intent, queue, daemon or schedule. Unknown send results are
    left to the existing sender's durable claim rules, never retried here.
    """
    from family_runtime_wsgi import _runtime
    from nexus_adaptacao.family_pilot_send_once import send_prepared_reply_once
    if type(send) is not bool or type(event_digest) is not str or not re.fullmatch('[0-9a-f]{64}',event_digest):
        raise ValueError('Exact persisted event required')
    runtime=_runtime(runtime_factory);clinic=runtime.options['clinic_id']
    sender=_recipient(runtime,event_digest)
    with runtime.provider.connect() as conn,closing(conn.cursor()) as cur:
        cur.execute('SELECT operation_id FROM nexus_family_calendar_writes WHERE clinic_id=%s AND source_event_digest=%s',
                    (clinic,event_digest))
        row=cur.fetchone()
        if cur.fetchone() is not None:raise ValueError('Ambiguous journal intent')
        cur.execute('SELECT delivery_state FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s',
                    (clinic,event_digest))
        state=cur.fetchone()
        if not state:raise ValueError('Committed event required')
    if row:return runtime.process(row[0],sender=sender,send=send)
    if not send or state!=('queued',):return {'calendar':None,'delivery':None}
    if runtime.sender_environment is None:raise PermissionError('Explicit sender configuration required')
    # Existing sender rechecks consent/role/binding and commits its one-use claim.
    delivery=send_prepared_reply_once(runtime.sender_environment,clinic_id=clinic,
        sender=sender,event_digest=event_digest)
    return {'calendar':None,'delivery':delivery}


def build_wsgi(*,legacy_application,bootstrap,enabled=False):
    from family_runtime_wsgi import build_application
    factory=build_runtime_factory(**bootstrap,enabled=enabled)
    return build_application(legacy_application=legacy_application,runtime_factory=factory,enabled=enabled)
