"""Current WRITE policy under a separately authenticated administrator boundary.

SCHEMA_SQL is review material, never applied here. No policy rows, permissions,
roles, consent or credentials are provisioned. Existing installations require a
separately approved migration adding refresh_authorized DEFAULT FALSE; it has NOT
been executed. Missing-column reads fail closed; no permission is inferred. Runtime must have SELECT only,
no schema/table ownership, mutation, sequence reset or trigger-disable privilege.
An approved administrator must independently record the actual clinic/human
consent and bind the intended stored WRITE credential. References alone prove
nothing; this repository relies on that protected authoritative DB ownership.
"""
from dataclasses import dataclass, field
import json
from .google_write_storage_profile import storage_profile as _storage_profile
from datetime import datetime

from .google_create_booking import _label
from .google_gate import CalendarScope
from .google_oauth_backend_http import OperatorContext
from .google_oauth_pg_storage import _digest, _unique_object
from .google_oauth_write_exchange import _aware
from .google_oauth_write_intents_pg import PostgresWriteOAuthIntentStore

SCHEMA_SQL = """
CREATE SCHEMA nexus_google_write_policy_v1;
CREATE SEQUENCE nexus_google_write_policy_v1.revision_seq AS BIGINT NO CYCLE;
CREATE TABLE nexus_google_write_policy_v1.policies (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 revision BIGINT NOT NULL CHECK (revision>0),
 valid_until TIMESTAMPTZ NOT NULL,
 write_enrollment_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 clinic_write_consented BOOLEAN NOT NULL DEFAULT FALSE,
 create_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 refresh_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 paused BOOLEAN NOT NULL DEFAULT TRUE, revoked BOOLEAN NOT NULL DEFAULT TRUE,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);
CREATE FUNCTION nexus_google_write_policy_v1.bump_revision() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 NEW.revision := nextval('nexus_google_write_policy_v1.revision_seq'::regclass);
 RETURN NEW;
END;
$$;
CREATE TRIGGER policy_revision BEFORE INSERT OR UPDATE
 ON nexus_google_write_policy_v1.policies FOR EACH ROW
 EXECUTE FUNCTION nexus_google_write_policy_v1.bump_revision();
"""


@dataclass(frozen=True,repr=False)
class CurrentWritePolicy:
    """Repository snapshot, not an approval issuer or provider-signed consent."""
    operator_id: str
    clinic_id: str
    calendar_id: str
    google_account: str = field(repr=False)
    professional_id: str
    unit_id: str
    policy_ref: str = field(repr=False)
    consent_ref: str = field(repr=False)
    credential_ref: str = field(repr=False)
    revision: int
    valid_until: datetime
    write_enrollment_authorized: bool = False
    clinic_write_consented: bool = False
    create_authorized: bool = False
    paused: bool = True
    revoked: bool = True
    refresh_authorized: bool = False
    cancel_authorized: bool = False
    reschedule_authorized: bool = False
    def __repr__(self):return 'CurrentWritePolicy(<authoritative repository snapshot>)'


class WritePolicyRejected(PermissionError):pass


class PostgresWritePolicyRepository:
    """Fresh current-state SELECTs only; no cache, admin mutator or issuer.

    Use fresh exclusive READ COMMITTED connections with bounded TLS/timeouts and
    redacted logs. Policy revision must change on EVERY update (trigger), cannot
    cycle/reset, and must survive deletion/recreation. Repeated snapshots are not
    a transactional lease over external provider requests.

    Cipher purpose: profile-separated google-write-policy-v1; AAD locator: binding_hash. Exact JSON
    fields are CurrentWritePolicy's nine string fields, all administrator-owned.
    Lookup HMAC binds all six operator/account/clinic/calendar/professional/unit
    fields. No HTTP parameters become a policy record or inferred consent.
    """
    def __init__(self,connect,cipher,*,index_key,clock,storage_profile='legacy-v1'):
        self._storage = _storage_profile(storage_profile)
        self._db=PostgresWriteOAuthIntentStore(connect,cipher,index_key=index_key,clock=clock,storage_profile=storage_profile)
        self._cipher,self._index,self._clock=cipher,index_key,clock
    def __repr__(self):return 'PostgresWritePolicyRepository(<trusted dependencies>)'

    def load_policy(self,context,*,professional_id,unit_id,include_cancel=False,include_reschedule=False):
        if type(context) is not OperatorContext:
            raise WritePolicyRejected('Current WRITE policy unavailable') from None
        return self._load_binding(dict(operator_id=context.operator_id,clinic_id=context.clinic_id,
            calendar_id=context.calendar_id,google_account=context.expected_google_account,
            professional_id=professional_id,unit_id=unit_id),context.expires_at,include_cancel=include_cancel,include_reschedule=include_reschedule)

    def _load_binding(self,fields,deadline,*,expected_principal=None,include_cancel=False,include_reschedule=False):
        """Internal exact custody lookup; never an authorization issuer."""
        try:
            if include_cancel and include_reschedule:raise ValueError()
            before=_aware(self._clock());deadline=_aware(deadline)
            keys=('operator_id','clinic_id','calendar_id','google_account','professional_id','unit_id')
            if type(fields) is not dict or set(fields)!=set(keys) or before>=deadline:raise ValueError()
            fields={key:fields[key] for key in keys}
            if any(not _label(value) for value in fields.values()):raise ValueError()
            CalendarScope(fields['calendar_id'],fields['professional_id'],fields['unit_id'])
            locator=_digest(self._index,self._storage.domain('google-write-policy-binding-v1'),list(fields.values()))
            with self._db._tx() as cur:
                if expected_principal is not None and self._storage.name != 'legacy-v1':
                    raise ValueError('V6 service custody requires separate verifier')
                if expected_principal is not None:
                    from .google_service_delegation_pg import _principal
                    from .google_service_read_credential import _check_source_read_custody
                    if _principal(cur)!=expected_principal:raise ValueError()
                    _check_source_read_custody(cur,expected_principal,'write_policy')
                cur.execute('SELECT revision,valid_until,write_enrollment_authorized,'
                    'clinic_write_consented,create_authorized,paused,revoked,refresh_authorized,key_id,nonce,ciphertext '+
                    (' ,cancel_authorized ' if include_cancel else ' ,reschedule_authorized ' if include_reschedule else '')+
                    f'FROM {self._storage.policy_schema}.policies WHERE binding_hash=%s',(locator,))
                row=cur.fetchone()
                if expected_principal is not None:
                    _check_source_read_custody(cur,expected_principal,'write_policy')
                    if _principal(cur)!=expected_principal:raise ValueError()
                observed=self._db._database_now(cur)
            if row is None or len(row)!=(12 if include_cancel or include_reschedule else 11):raise ValueError()
            cancel=row[11] if include_cancel else False
            reschedule=row[11] if include_reschedule else False
            if type(cancel) is not bool or type(reschedule) is not bool:raise ValueError()
            revision,expiry=row[:2];flags=row[2:8]
            if (type(revision) is not int or not 1<=revision<=9223372036854775807
                    or any(type(flag) is not bool for flag in flags)
                    or not before<=observed<_aware(expiry)):raise ValueError()
            raw=self._cipher.open(self._storage.domain('google-write-policy-v1'),locator,row[8:11])
            if type(raw) is not bytes or len(raw)>16384:raise ValueError()
            data=json.loads(raw,object_pairs_hook=_unique_object)
            if (type(data) is not dict or set(data)!=set(fields)|{'policy_ref','consent_ref','credential_ref'}
                    or any(not _label(value) for value in data.values())
                    or any(data[key]!=value for key,value in fields.items())
                    or len(data['policy_ref'])>128
                    or len(data['credential_ref'])!=64
                    or any(c not in '0123456789abcdef' for c in data['credential_ref'])):raise ValueError()
            final=_aware(self._clock())
            if not observed<=final<min(expiry,deadline):raise ValueError()
            return CurrentWritePolicy(**data,revision=revision,valid_until=expiry,
                write_enrollment_authorized=flags[0],clinic_write_consented=flags[1],
                create_authorized=flags[2],paused=flags[3],revoked=flags[4],refresh_authorized=flags[5],cancel_authorized=cancel,reschedule_authorized=reschedule)
        except Exception:
            raise WritePolicyRejected('Current WRITE policy unavailable') from None
