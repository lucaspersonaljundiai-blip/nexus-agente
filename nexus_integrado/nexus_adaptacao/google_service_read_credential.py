"""Prepared service READ credential composition; default off, no provider I/O.

Sponsor means CURRENT protected clinic-policy sponsor, never original enroller
(the legacy READ vault does not retain enroller/client provenance). Identity is
obtained from the actual DB service delegation reader, not a caller DTO, cookie
or fabricated OperatorContext. Shared DSN remains service-wide identity.

read_envelope_ref is HMAC over the exact stored READ envelope, NOT a stable
credential ID or authority. Its bytes are existing _digest canonical UTF-8 JSON:
["nexus-oauth-index-v1","calendar-read-envelope-reference-v1",
 [binding_hash.hex(),key_id,nonce.hex(),ciphertext.hex()]]. Re-encryption or row
replacement invalidates delegation; only separately approved provisioning can
bind a replacement. Nothing here issues grants, refreshes tokens or migrates SQL.

Every service policy/vault transaction rechecks its actual DB principal before
and after SELECT, matching the verified delegation database/role OIDs and names.
Shared callable identity alone is not evidence of connection identity.
Trusted connection/cipher/index custody must be shared; actual protected ACLs,
DBA ownership and bounded authenticated connections remain prerequisites. These
repeated current snapshots are NOT a revocation lease. An eventual provider
adapter must repeat authorization around each page; this module does not provide
one or return a ClinicGoogleReadGrant. Never serialize returned sensitive memory.
"""
from dataclasses import dataclass,field
from datetime import datetime,timedelta
from .google_oauth_backend_http import VerifiedAccountBinding
from .google_oauth_pg_storage import PostgresOAuthStorage,StoredGoogleReadCredential
from .google_calendar_read_policy_pg import PostgresCalendarReadPolicyRepository
from .google_operator_calendar_reader import CurrentCalendarReadPolicy
from .google_service_delegation_pg import PostgresDatabaseServiceDelegationReader,CurrentDatabaseServiceDelegation,_aware

_READ='https://www.googleapis.com/auth/calendar.events.readonly'

class ServiceReadCredentialUnavailable(PermissionError):pass

@dataclass(frozen=True,repr=False)
class ServiceReadCredentialSnapshot:
    delegation: CurrentDatabaseServiceDelegation = field(repr=False)
    policy: CurrentCalendarReadPolicy = field(repr=False)
    access_token: str = field(repr=False,compare=False)
    expires_at: datetime
    read_envelope_ref: str = field(repr=False)
    granted_scopes: tuple[str,...]
    def __repr__(self):return 'ServiceReadCredentialSnapshot(<redacted>, not_a_lease=True)'


class GoogleServiceReadCredentialReader:
    def __init__(self,*,delegations,policies,vault,clock,enabled=False):
        if (type(delegations) is not PostgresDatabaseServiceDelegationReader
                or type(policies) is not PostgresCalendarReadPolicyRepository
                or type(vault) is not PostgresOAuthStorage
                or not callable(clock) or type(enabled) is not bool):
            raise ValueError('Explicit service READ custody required')
        sources=(delegations._store,policies,vault)
        if any(source._connect!=vault._connect or source._cipher is not vault._cipher
               or source._index_key!=vault._index_key for source in sources):
            raise ValueError('Shared service READ custody required')
        self._delegations,self._policies,self._vault=delegations,policies,vault
        self._clock,self._enabled=clock,enabled
    def __repr__(self):return 'GoogleServiceReadCredentialReader(<protected custody>)'

    def read(self,*,sponsor_operator_id,clinic_id,calendar_id,google_account,
             service_id,professional_id,unit_id,credential_ref):
        try:
            if not self._enabled or self._vault.identity_profile_enabled is not True:raise ValueError()
            before=_aware(self._clock());checked=before
            scope=dict(sponsor_operator_id=sponsor_operator_id,clinic_id=clinic_id,
                calendar_id=calendar_id,google_account=google_account,service_id=service_id,
                professional_id=professional_id,unit_id=unit_id,purpose='calendar_read',credential_ref=credential_ref)
            delegation=self._delegations.read(**scope)
            principal={key:getattr(delegation,key) for key in
                       ('database_oid','database_name','role_oid','role_name')}
            binding=dict(operator_id=sponsor_operator_id,clinic_id=clinic_id,
                         calendar_id=calendar_id,google_account=google_account)
            def policy():
                result=self._policies._load_binding(binding,delegation.valid_until,expected_principal=principal)
                if (result.read_authorized is not True or result.clinic_consented is not True
                        or result.paused is not False or result.revoked is not False
                        or (result.scope.professional_id,result.scope.unit_id)!=(professional_id,unit_id)):
                    raise ValueError()
                return result
            first=policy()
            account=VerifiedAccountBinding(clinic_id,calendar_id,google_account)
            credential=self._vault._load_read_credential(account,expected_principal=principal)
            def check_time():
                nonlocal checked
                now=_aware(self._clock())
                if (now<checked or now<delegation.valid_from
                        or now>=min(delegation.valid_until,first.valid_until)
                        or now+timedelta(minutes=2)>=credential.expires_at):raise ValueError()
                checked=now
            def check_credential(value):
                if (type(value) is not StoredGoogleReadCredential
                        or (value.clinic_id,value.calendar_id,value.google_account)!=(clinic_id,calendar_id,google_account)
                        or value.granted_scopes!=(_READ,'openid')
                        or value.read_envelope_ref!=credential_ref):raise ValueError()
            check_credential(credential);check_time()
            if policy()!=first or self._delegations.read(**scope)!=delegation:raise ValueError()
            # Detect rotation/reconciliation locks appearing during policy/role I/O.
            final=self._vault._load_read_credential(account,expected_principal=principal)
            check_credential(final)
            if final!=credential or final.access_token!=credential.access_token:raise ValueError()
            check_time()
            return ServiceReadCredentialSnapshot(delegation,first,credential.access_token,
                credential.expires_at,credential.read_envelope_ref,credential.granted_scopes)
        except Exception:
            raise ServiceReadCredentialUnavailable('Service READ credential unavailable') from None


def _check_source_read_custody(cursor, principal, source):
    """Service-only fixed source ACL checks; no arbitrary SQL/authority callback.

    Still requires a trusted DBA and no SECURITY DEFINER/escalation escape.
    These checks do not purport to be a complete PostgreSQL security audit.
    """
    if source=='policy':
        schema='nexus_calendar_policy_v1'
        objects=(('policies',False),('revision_seq',True))
    elif source=='vault':
        schema='nexus_oauth_v1'
        objects=(('tokens',False),('enrollment_locks',False))
    elif source=='write_policy':
        schema='nexus_google_write_policy_v1'
        objects=(('policies',False),('revision_seq',True))
    elif source=='write_vault':
        schema='nexus_google_write_oauth_v1'
        objects=(('credentials',False),('credential_locks',False))
    else:raise ValueError()
    role=principal['role_oid']
    cursor.execute('SELECT n.nspowner=%s,pg_catalog.has_schema_privilege(%s,n.oid,\'CREATE\') '
        'FROM pg_catalog.pg_namespace n WHERE n.nspname=%s',(role,role,schema))
    row=cursor.fetchone()
    if type(row) not in (tuple,list) or len(row)!=2 or any(v is not False for v in row):raise ValueError()
    for table,sequence in objects:
        privilege=("pg_catalog.has_sequence_privilege(%s,t.oid,'USAGE,UPDATE')" if sequence else
            "pg_catalog.has_table_privilege(%s,t.oid,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')")
        column='FALSE' if sequence else "pg_catalog.has_any_column_privilege(%s,t.oid,'INSERT,UPDATE,REFERENCES')"
        params=(role,role,schema,table) if sequence else (role,role,role,schema,table)
        cursor.execute('SELECT t.relowner=%s,'+privilege+','+column+
            ' FROM pg_catalog.pg_class t JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace '
            'WHERE n.nspname=%s AND t.relname=%s',params)
        row=cursor.fetchone()
        if type(row) not in (tuple,list) or len(row)!=3 or any(v is not False for v in row):raise ValueError()
