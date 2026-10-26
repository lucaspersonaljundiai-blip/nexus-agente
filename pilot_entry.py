"""Explicit host entry. No startup, credentials, connections or activation."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent/'nexus_integrado'))
from family_runtime import FamilyRuntime
# Eager real imports: missing custody dependencies MUST fail startup.
from nexus_adaptacao.meta_authenticated_ingress_pg import PostgresAuthenticatedMetaIngress
from nexus_adaptacao.google_service_approved_config_pg import GoogleServiceApprovedConfigReader
from nexus_adaptacao.google_confirmed_create_owner_pg import stage_confirmed_create_in_transaction
from test_participant_create_pg import TestParticipantCreateProducer
from test_participant_admin_pg import TestParticipantAdmin
from family_button_authority import FamilyButtonAuthority
from nexus_adaptacao.family_calendar_provider_pg import FamilyCalendarProviderPG

def build_family_runtime(*,producer,load_configuration,authenticate_configuration,
        grant_for_binding,clock,ingest_options,sender_environment=None,enabled=False,
        read_grant_factory=None):
    """One authority for provider, journal and existing CREATE owner.
    Host loaders must use protected approved config custody; no request callbacks.
    All connections/cipher/key/route values come from explicit configured custody.
    """
    if type(producer) is not TestParticipantCreateProducer:
        raise ValueError('Existing protected producer required')
    authority=FamilyButtonAuthority(producer,digest_key=ingest_options['digest_key'],enabled=enabled)
    provider=FamilyCalendarProviderPG(producer.ingress._store._connect,load_configuration,
        authenticate_configuration,authority,enabled=enabled)
    return FamilyRuntime(provider=provider,grant_for_binding=grant_for_binding,clock=clock,
        ingest_options=ingest_options,app_secret=producer.ingress._secret,
        clinic_phone_ids=producer.ingress._routes,sender_environment=sender_environment,enabled=enabled,
        read_grant_factory=read_grant_factory)

def run_step(cursor, *, step, admin=None, producer=None, **arguments):
    """Host supplies protected configured objects and owns transaction lifecycle.
    Use a fresh transaction per step. Commit/ACK before any subsequent dispatch.
    No provider dispatch or sender integration is implemented by this entry.
    """
    if step=='provision' and type(admin) is TestParticipantAdmin:
        return admin.provision(cursor,**arguments)
    if type(producer) is not TestParticipantCreateProducer:
        raise ValueError('Explicit protected producer required')
    if step=='prompt':return producer.prepare_prompt(cursor,**arguments)
    if step=='confirm':return producer.confirm(cursor,**arguments)
    if step in ('claim','reconcile'):
        return producer.stage_execution(cursor,action=step,**arguments)
    raise ValueError('Unsupported step')
