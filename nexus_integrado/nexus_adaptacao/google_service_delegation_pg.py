"""Prepared DB-authenticated SERVICE delegation reader, default off/unwired.

Not worker identity/isolation, patient consent, Google authorization, execution
lease or OperatorContext. A shared DSN identifies the whole application service.
Connection factory MUST open a fresh exclusive bounded connection to the trusted
PostgreSQL authority using authenticated TLS (or reviewed equivalent). No DSN,
role name, principal header or credential is accepted from a request here.

PG16+ SYSTEM_USER must identify original SCRAM login, matching session/current
role; trust/peer/cert/MD5 exchanges or unsupported servers fail closed. An md5
HBA label is accepted only with live trusted-factory SCRAM evidence for this
exact connection and expected role, never from the label alone.
This avoids treating a superuser's SET SESSION AUTHORIZATION as original login.
Role OIDs are database-cluster-local identities, not globally immutable IDs;
drop/recreate/restore/rename requires separately reviewed re-provisioning. Role
membership, privileged attributes, database/protected-object ownership and write
privileges on the delegation table are rejected. This is not an exhaustive audit
of SECURITY DEFINER routines, PUBLIC grants or every permission in the database.
Trusted DBA-owned schema/ACL and no privilege escalation path are prerequisites.

Only SELECT/SHOW plus transaction cleanup. No grant issuance, role/DDL creation,
Google API/refresher/enrollment use or human API changes. Current delegation and
principal are re-read; returned snapshots are not leases against revocation.
Primary semantics: https://www.postgresql.org/docs/current/functions-info.html
and https://www.postgresql.org/docs/current/view-pg-roles.html .
"""
from dataclasses import dataclass
from datetime import datetime
import re
from .google_operator_login_pg import PostgresOperatorLoginStore

_PURPOSE='database-service-delegation-v1'
_SCOPE=('sponsor_operator_id','clinic_id','calendar_id','google_account','service_id',
        'professional_id','unit_id','purpose','credential_ref')
_PRINCIPAL=('database_oid','database_name','role_oid','role_name')
_TABLE='nexus_google_service_delegation_v1.delegations'

# Every identity value is returned by the authenticated database, not the caller.
_PRINCIPAL_SQL="""SELECT session_user::text,current_user::text,system_user,
 d.oid::bigint,d.datname::text,r.oid::bigint,r.rolname::text,
 r.rolcanlogin,r.rolsuper,r.rolcreaterole,r.rolcreatedb,r.rolreplication,r.rolbypassrls,
 EXISTS(SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.member=r.oid),
 d.datdba=r.oid,
 EXISTS(SELECT 1 FROM pg_catalog.pg_namespace n
        WHERE n.nspname='nexus_google_service_delegation_v1' AND n.nspowner=r.oid),
 EXISTS(SELECT 1 FROM pg_catalog.pg_class t JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace
        WHERE n.nspname='nexus_google_service_delegation_v1' AND t.relname='delegations' AND t.relowner=r.oid),
 pg_catalog.has_schema_privilege(r.oid,'nexus_google_service_delegation_v1','CREATE'),
 pg_catalog.has_table_privilege(r.oid,'nexus_google_service_delegation_v1.delegations',
                               'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),
 pg_catalog.has_any_column_privilege(r.oid,'nexus_google_service_delegation_v1.delegations',
                                    'INSERT,UPDATE,REFERENCES'),
 pg_catalog.has_sequence_privilege(r.oid,'nexus_google_service_delegation_v1.revision_seq','USAGE,UPDATE')
 FROM pg_catalog.pg_roles r JOIN pg_catalog.pg_database d ON d.datname=pg_catalog.current_database()
 WHERE r.rolname=session_user"""


class ServiceDelegationUnavailable(PermissionError):pass


@dataclass(frozen=True,repr=False)
class CurrentDatabaseServiceDelegation:
    database_oid:int
    database_name:str
    role_oid:int
    role_name:str
    sponsor_operator_id:str
    clinic_id:str
    calendar_id:str
    google_account:str
    service_id:str
    professional_id:str
    unit_id:str
    purpose:str
    credential_ref:str
    grant_ref:str
    revision:int
    valid_from:datetime
    valid_until:datetime


def _label(value):
    return type(value) is str and 1<=len(value)<=250 and all(33<=ord(c)<=126 for c in value)


def _aware(value):
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:raise ValueError()
    return value


def _principal(cur):
    cur.execute(_PRINCIPAL_SQL);row=cur.fetchone()
    if type(row) not in (tuple,list) or len(row)!=21:raise ValueError()
    session,current,original,dboid,dbname,oid,name,*flags=row
    original_ok=original=='scram-sha-256:'+session if type(session) is str else False
    if not original_ok and type(session) is str and original=='md5:'+session:
        from .google_service_scram_pg import _expected_scram_role
        original_ok=_expected_scram_role(cur)==session
    if (not all(_label(v) for v in (session,current,dbname,name)) or session!=current or session!=name
            or not original_ok
            or any(type(v) is not int or not 1<=v<=4294967295 for v in (dboid,oid))
            or any(type(flag) is not bool for flag in flags)
            or flags[0] is not True or any(flags[1:])):raise ValueError()
    return dict(database_oid=dboid,database_name=dbname,role_oid=oid,role_name=name)


class PostgresDatabaseServiceDelegationReader:
    def __init__(self,*,connect,cipher,index_key,clock,enabled=False):
        if not callable(clock) or type(enabled) is not bool:raise ValueError('Explicit delegation dependencies required')
        self._store=PostgresOperatorLoginStore(connect,cipher,index_key=index_key)
        self._clock,self._enabled=clock,enabled
    def __repr__(self):return 'PostgresDatabaseServiceDelegationReader(<protected service custody>)'

    @staticmethod
    def _now(cur,minimum,deadline=None):
        cur.execute('SELECT pg_catalog.clock_timestamp()');row=cur.fetchone()
        if type(row) not in (tuple,list) or len(row)!=1:raise ValueError()
        now=_aware(row[0])
        if now<minimum or (deadline is not None and now>=deadline):raise ValueError()
        return now

    def _grant(self,cur,binding,minimum):
        locator=self._store._index(_PURPOSE,binding)
        cur.execute('SELECT revision,valid_from,valid_until,authorized,revoked,key_id,nonce,ciphertext '
            'FROM '+_TABLE+' WHERE binding_hash=%s',(locator,));row=cur.fetchone()
        if type(row) not in (tuple,list) or len(row)!=8:raise ValueError()
        revision,start,end,authorized,revoked=row[:5]
        if (type(revision) is not int or not 1<=revision<=9223372036854775807
                or authorized is not True or revoked is not False or not _aware(start)<_aware(end)):raise ValueError()
        now=self._now(cur,minimum,end)
        if now<start:raise ValueError()
        data=self._store._open(_PURPOSE,locator,row[5:])
        if (type(data) is not dict or set(data)!=set(binding)|{'grant_ref'}
                or any(type(data[k]) is not type(value) or data[k]!=value for k,value in binding.items())
                or not _label(data['grant_ref'])):raise ValueError()
        final=self._now(cur,now,end)
        return CurrentDatabaseServiceDelegation(**data,revision=revision,valid_from=start,valid_until=end),final

    def read(self,*,sponsor_operator_id,clinic_id,calendar_id,google_account,service_id,
             professional_id,unit_id,purpose,credential_ref):
        """Scope selects an exact protected row; caller fields never prove authority."""
        try:
            if not self._enabled:raise ValueError()
            scope=dict(sponsor_operator_id=sponsor_operator_id,clinic_id=clinic_id,calendar_id=calendar_id,
                google_account=google_account,service_id=service_id,professional_id=professional_id,
                unit_id=unit_id,purpose=purpose,credential_ref=credential_ref)
            if (any(not _label(v) for v in scope.values()) or purpose not in ('calendar_read','calendar_create')
                    or re.fullmatch('[0-9a-f]{64}',credential_ref) is None):raise ValueError()
            before=_aware(self._clock())
            with self._store._tx() as cur:
                cur.execute('SHOW transaction_isolation')
                if cur.fetchone()!=('read committed',):raise ValueError()
                principal=_principal(cur);binding=principal|scope
                first,checked=self._grant(cur,binding,before)
                if _principal(cur)!=principal:raise ValueError()
                second,checked=self._grant(cur,binding,checked)
                if first!=second or _principal(cur)!=principal:raise ValueError()
                checked=self._now(cur,checked,second.valid_until)
            # Even a read-only transaction's completion can block or fail.
            after=_aware(self._clock())
            if not checked<=after<second.valid_until:raise ValueError()
            return second
        except Exception:
            raise ServiceDelegationUnavailable('Current service delegation unavailable') from None
