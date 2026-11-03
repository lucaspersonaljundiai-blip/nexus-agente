"""Private CAS adapter for the EXISTING operator-scope pilot; no provisioning.

No connect, environment discovery, migration, new consent or I/O on import.
Supply an already authorized private connection and a trusted DrainGuard whose
implementation proves current exclusive supervisor drain. No concrete live
DrainGuard is supplied; absence of that evidence blocks ALL DB operations here.
Do not use with a service-delegation consumer that pins READ envelope references.
"""
from abc import ABC,abstractmethod
from transaction_guard import require_transactional
from policy_profile import expected_expiry,check_time,profile_pin
from dataclasses import dataclass
from datetime import timedelta
import json
import common
import provision_read_policy as spec
import renew_read_once as read_renewal
from read_decoder import decode
from maintenance import Policy,Credential,COLUMNS,cas_statement,_policy_ok,_transition
from nexus_adaptacao.google_oauth_pg_storage import _digest,_binding,_unique_object
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
from nexus_adaptacao.google_approved_service_config_pg import _decode_approved_row

PIN=('85b98edf944f4b699f8eaad4fd379bd4',1,'cfc98b2f28ead9383a52087606512c524cd2dc495ac07c69ce3b1ff10345eca9')
SERVICE='consulta-piloto'


def validate_scope_payload(data,fields,profile=None):
    pin=profile_pin(profile,PIN)
    expected=dict(fields,source_ref=pin[0],config_revision=pin[1],config_digest=pin[2],max_age_seconds=60)
    common.require(type(data) is dict and set(data)==set(expected)
        and type(data.get('config_revision')) is int and type(data.get('max_age_seconds')) is int
        and data==expected)
    return expected


class DrainGuard(ABC):
    @abstractmethod
    def assert_current(self, fence):
        """Verify real drain/exclusion/deployment identity; return None or raise.

        Must exclude START/other processes/admin refresh for the ENTIRE operation,
        including crashes. Check actual process inventory, shutdown completion,
        in-flight requests and unresolved create journal outcomes. Historical
        'never started', caller booleans and one HTTP response do not suffice.
        This interface grants no authority; its operational adapter is external.
        """


@dataclass(frozen=True,repr=False)
class Snapshot:
    policy: Policy
    decoded_policy: object
    scope_row: tuple
    config_row: tuple
    custody: object
    read: Credential
    write: Credential
    read_envelope_ref: str


class CommitUncertain(RuntimeError):pass


class PolicyAdapter:
    def _validate_guard(self,guard):
        if not isinstance(guard,DrainGuard):raise TypeError('Trusted drain adapter required')
    def __init__(self, *, deps, store, vault, payload, user, client_id, guard, profile=None, changes_enabled=False):
        if type(changes_enabled) is not bool:raise PermissionError('Explicit changes profile required')
        self.changes_enabled=changes_enabled
        self._validate_guard(guard)
        expected_expiry(profile);self.profile=profile
        fields={k:payload[k] for k in common.POLICY_KEYS}
        common.require(fields['operator_id']==spec.OPERATOR and fields['clinic_id']==spec.CLINIC
            and fields['calendar_id']==spec.CALENDAR
            and fields['professional_id']==spec.FIXED['professional_id']
            and fields['unit_id']==spec.FIXED['unit_id']
            and payload['calendar_timezone']==spec.FIXED['calendar_timezone'])
        common.require(type(fields['google_account']) is str and fields['google_account'].isascii()
            and fields['google_account'].isdigit() and 1<=len(fields['google_account'])<=255)
        common.require(type(client_id) is str and bool(client_id) and type(user) is str and bool(user))
        self.deps,self.store,self.vault=deps,store,vault
        self.payload,self.fields,self.user,self.client_id=dict(payload),fields,user,client_id
        self.guard=guard
    def _drained(self,fence):
        # A boolean return is explicitly NOT accepted as proof.
        if self.guard.assert_current(fence) is not None:raise PermissionError('Drain evidence unavailable')
    def _scope_custody(self,cur):
        table='nexus_operator_pilot_scope_v1.scopes';role=common.migrate.ROLE
        cur.execute("SELECT has_schema_privilege(%s,'nexus_operator_pilot_scope_v1','USAGE'),has_schema_privilege(%s,'nexus_operator_pilot_scope_v1','CREATE'),has_table_privilege(%s,%s,'SELECT'),has_table_privilege(%s,%s,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),has_any_column_privilege(%s,%s,'INSERT,UPDATE,REFERENCES'),has_table_privilege(%s,%s,'SELECT WITH GRANT OPTION'),has_sequence_privilege(%s,'nexus_operator_pilot_scope_v1.revision_seq','USAGE,SELECT,UPDATE')",(role,role,role,table,role,table,role,table,role,table,role))
        common.require(cur.fetchone()==(True,False,True,False,False,False,False))
        objects=('nexus_operator_pilot_scope_v1.scopes','nexus_google_write_policy_v1.policies',
                 'nexus_approved_service_config_v1.heads','nexus_approved_service_config_v1.revisions')
        rows=[]
        for name in objects:
            cur.execute('''SELECT c.relowner,c.relacl::text,n.nspacl::text,
              c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user),
              (SELECT string_agg(a.attname||':'||coalesce(a.attacl::text,''),',' ORDER BY a.attnum)
               FROM pg_catalog.pg_attribute a WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped)
              FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
              WHERE c.oid=%s::regclass''',(name,))
            row=cur.fetchone();common.require(row is not None and row[3] is True)
            rows.append(tuple(row))
        # Existing policy revision trigger must remain enabled, ordinary and
        # owned by the policy owner. No DDL or sequence reset is performed.
        cur.execute('''SELECT t.tgenabled,p.prosecdef,p.proowner=c.relowner,
          pg_get_triggerdef(t.oid),pg_get_functiondef(p.oid),s.relacl::text,s.relowner,
          s.relowner=c.relowner
          FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
          JOIN pg_catalog.pg_proc p ON p.oid=t.tgfoid
          JOIN pg_catalog.pg_class s ON s.relnamespace=c.relnamespace AND s.relname='revision_seq'
          WHERE c.oid='nexus_google_write_policy_v1.policies'::regclass
          AND t.tgname='policy_revision' AND p.proname='bump_revision'
          AND p.pronamespace=c.relnamespace AND NOT t.tgisinternal''')
        trigger=cur.fetchone()
        common.require(trigger is not None and trigger[:3]==('O',False,True) and trigger[7] is True)
        return tuple(rows),tuple(trigger)
    def capture(self,conn,fence,*,lock_policy=False):
        require_transactional(conn,idle=True)
        return self._capture(conn,fence,lock_policy=lock_policy)
    def _capture(self,conn,fence,*,lock_policy=False):
        require_transactional(conn)
        self._drained(fence)
        with conn.cursor() as cur:
            return self._capture_cursor(cur,fence,lock_policy=lock_policy)
    def _capture_cursor(self,cur,fence,*,lock_policy=False,maintenance_observe=False,readonly=False):
        """Shared exact decoder/custody checks, including caller-owned gate cursor.

        maintenance_observe is private read-only MVCC evidence DURING refresh;
        it never claims unlocked credentials and never supports policy mutation.
        Default preserves all original locking and lock-absence requirements.
        """
        if type(readonly) is not bool or readonly and not maintenance_observe:
            raise PermissionError('Read-only mode requires observation')
        if type(maintenance_observe) is not bool or maintenance_observe and lock_policy:
            raise PermissionError('Read-only observation mode required')
        self._drained(fence)
        profile=getattr(self,'profile',None);pin=profile_pin(profile,PIN)
        cur.execute('SHOW transaction_isolation');common.require(cur.fetchone()==('read committed',))
        custody=(common.custody(cur,self.user,readonly=readonly,changes_enabled=getattr(self,'changes_enabled',False)),self._scope_custody(cur),
                 read_renewal.custody(cur,self.user,readonly=readonly),spec.custody(cur))
        common.principal(cur,self.store,self.fields,not maintenance_observe)
        cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0];check_time(now,profile)
        fields=self.fields;binding=self.vault._binding_fields(common.binding_fields(fields))
        cur.execute('''SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext
          FROM nexus_google_write_oauth_v1.credentials c WHERE binding_hash=%s
          '''+('' if maintenance_observe else '''AND NOT EXISTS(SELECT 1 FROM nexus_google_write_oauth_v1.credential_locks l
          WHERE l.binding_hash=c.binding_hash) FOR SHARE OF c'''),(binding,))
        wr=cur.fetchone();secret,reference,expiry=self.vault._decode_fields(common.binding_fields(fields),wr)
        common.require(secret.get('oauth_client_id')==self.client_id)
        write=Credential(tuple(fields[k] for k in common.KEYS)+(self.client_id,
            tuple(secret['granted_scopes']),reference.hex(),bytes(wr[1]).hex(),secret['enrollment_reference']),expiry,not maintenance_observe)
        del secret
        ph=_digest(self.deps.index_key,'google-write-policy-binding-v1',[fields[k] for k in common.POLICY_KEYS])
        columns=COLUMNS+(('cancel_authorized','reschedule_authorized') if getattr(self,'changes_enabled',False) else ())
        cur.execute('SELECT '+','.join(columns)+' FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s'+('' if maintenance_observe else ' FOR UPDATE' if lock_policy else ' FOR SHARE'),(ph,))
        row=cur.fetchone();common.require(row is not None and len(row)==len(columns))
        p=Policy(ph,*row);p.columns();_policy_ok(p,now);common.require(p.valid_until==expected_expiry(profile))
        semantic=common.policy(cur,self.deps,fields,reference,not maintenance_observe)
        common.require(semantic.revision==p.revision and semantic.create_authorized==p.create_authorized)
        scope_fields=dict(fields);scope_fields['service_id']=SERVICE
        order=('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')
        sh=self.store._index('operator-pilot-scope-v1',[scope_fields[k] for k in order])
        cur.execute('SELECT revision,valid_until,enabled,revoked,key_id,nonce,ciphertext FROM nexus_operator_pilot_scope_v1.scopes WHERE binding_hash=%s'+('' if maintenance_observe else ' FOR SHARE'),(sh,))
        sr=cur.fetchone();common.require(sr is not None and len(sr)==7 and type(sr[0]) is int and sr[0]>0
            and sr[1]==expected_expiry(profile) and sr[2] is True and sr[3] is False)
        validate_scope_payload(self.store._open('operator-pilot-scope-v1',sh,sr[4:]),scope_fields,profile=profile)
        cb={k:scope_fields[k] for k in ('clinic_id','calendar_id','service_id','professional_id','unit_id')}
        ch=self.store._index('approved-service-config-v1',list(cb.values()))
        cur.execute('''SELECT h.source_ref,h.revoked_at,h.revocation_ref,r.revision,r.config_digest,r.valid_from,r.valid_until,r.approved_at,r.supersedes_revision,r.key_id,r.nonce,r.ciphertext
          FROM nexus_approved_service_config_v1.heads h JOIN nexus_approved_service_config_v1.revisions r ON (r.binding_hash,r.revision)=(h.binding_hash,h.revision)
          WHERE h.binding_hash=%s'''+('' if maintenance_observe else ' FOR SHARE OF h,r'),(ch,))
        cr=cur.fetchone();approved=_decode_approved_row(self.store,cr,cb,now,revision=pin[1],digest=pin[2])
        common.require(approved.source_ref==pin[0] and approved.approver_subject==fields['google_account']
            and approved.approver_ref==fields['operator_id'])
        if profile is not None:
            common.require(cr[5]<=profile.valid_from and cr[6]>=profile.authority_until)
        # Exact content is already bound by PIN digest/revision. No proposal
        # or consent data is created or taken from a browser request.
        rh=_binding(VerifiedAccountBinding(fields['clinic_id'],fields['calendar_id'],fields['google_account']),self.deps.index_key)
        read_renewal.authorize(cur,self.deps,self.payload,self.store,locking=not maintenance_observe,profile=profile)
        cur.execute('''SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens t
          WHERE binding_hash=%s '''+('' if maintenance_observe else '''AND NOT EXISTS(SELECT 1 FROM nexus_oauth_v1.enrollment_locks l
          WHERE l.binding_hash=t.binding_hash) FOR SHARE OF t'''),(rh,))
        rr=cur.fetchone();data,rexpiry=decode(self.deps.cipher,rh,rr,self.payload)
        # Stable identity is NOT the volatile envelope reference. Legacy
        # READ has no stored OAuth client ID; do not invent provenance.
        read=Credential(tuple(data[k] for k in ('clinic_id','calendar_id','google_account'))+
            (tuple(data['granted_scopes']),),rexpiry,not maintenance_observe)
        envelope_ref=_digest(self.deps.index_key,'calendar-read-envelope-reference-v1',
            [rh.hex(),rr[0],bytes(rr[1]).hex(),bytes(rr[2]).hex()]).hex()
        del data
        self._drained(fence)
        return Snapshot(p,semantic,tuple(sr),tuple(cr),custody,read,write,envelope_ref)
    def cas(self,conn,fence,expected,*,enable):
        """Full-row CAS + trigger revision + ACK. Never retry on any failure.

        Caller owns connection lifetime. capture() transactions must be closed
        before Google I/O. This function commits once; unknown ACK raises a
        distinct sanitized exception without pretending to roll back.
        """
        # Outside the rollback handler: never touch a foreign transaction.
        require_transactional(conn,idle=True)
        committing=False
        try:
            current=self._capture(conn,fence,lock_policy=True)
            common.require(current.policy==expected.policy and current.decoded_policy==expected.decoded_policy
                and current.scope_row==expected.scope_row and current.config_row==expected.config_row
                and current.custody==expected.custody
                and current.read.identity==expected.read.identity and current.write.identity==expected.write.identity)
            if enable:
                with conn.cursor() as cur:
                    cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
                common.require(min(current.read.expires_at,current.write.expires_at)>now+timedelta(minutes=2))
            self._drained(fence)
            with conn.cursor() as cur:
                sql,args=cas_statement(expected.policy,enable=enable);cur.execute(sql,args)
                row=cur.fetchone();common.require(row is not None and cur.fetchone() is None)
                changed=Policy(expected.policy.binding_hash,*row);_transition(expected.policy,changed,enable)
            after=self._capture(conn,fence,lock_policy=True)
            common.require(after.policy==changed and after.scope_row==expected.scope_row
                and after.config_row==expected.config_row and after.custody==expected.custody
                and after.decoded_policy.consent_ref==expected.decoded_policy.consent_ref
                and after.decoded_policy.credential_ref==expected.decoded_policy.credential_ref
                and after.decoded_policy.policy_ref==expected.decoded_policy.policy_ref
                and after.read.identity==expected.read.identity and after.write.identity==expected.write.identity)
            self._drained(fence)
            committing=True;conn.commit();return after
        except Exception as exc:
            if committing:raise CommitUncertain('Policy COMMIT uncertain; do not retry') from None
            try:conn.rollback()
            except Exception:raise CommitUncertain('Rollback unconfirmed; reconcile privately') from None
            from nexus_adaptacao.pilot_refresh_fence_pg import MaintenanceDeadlineExceeded
            if type(exc) is MaintenanceDeadlineExceeded:raise MaintenanceDeadlineExceeded() from None
            raise PermissionError('Policy maintenance rejected; no COMMIT attempted') from None
