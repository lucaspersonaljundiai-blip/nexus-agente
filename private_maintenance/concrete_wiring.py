"""Concrete private callbacks, default off; no connection/env discovery or DDL.

Default reuses EXACT historical PolicyAdapter pins/expiry. A new private profile
requires explicit allow_approved_profile=True plus exact protected DB approval,
current implementation digest, and matching already-approved source policies.
The new approval table does not replace existing READ/WRITE consent or policy.
"""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
from datetime import timedelta
import common
from finite_refresh import FiniteRefreshApproval
from policy_profile import PrivatePolicyProfile
from policy_adapter import PolicyAdapter,PIN
import provision_read_policy as historical_spec
from private_ports import PrivateMaintenancePorts
from fenced_maintenance import FencedLiveChecks
from transaction_guard import require_transactional
from nexus_adaptacao.google_oauth_pg_storage import _binding,_digest
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence


def implementation_digest():
    """Bind all private/application Python sources, not third-party libraries.

    The selection rule is fixed: every .py in this private tree except test_*
    and every .py in the runtime nexus_adaptacao package. Adding, removing or
    changing authorization helpers changes the digest. Third-party dependency
    versions/process/deployment custody remain separately reviewed requirements.
    """
    root=Path(__file__).resolve().parent
    import nexus_adaptacao.pilot_refresh_fence_pg as gate_module
    runtime=Path(gate_module.__file__).resolve().parent
    files={}
    for prefix,base in (('private',root),('runtime',runtime)):
        for path in sorted(base.rglob('*.py')):
            if path.name.startswith('test_') or '__pycache__' in path.parts:continue
            files[prefix+'/'+path.relative_to(base).as_posix()]=hashlib.sha256(path.read_bytes()).hexdigest()
    return hashlib.sha256(json.dumps(files,sort_keys=True,separators=(',',':')).encode()).hexdigest()


class _ReadScope:
    """Internal scope, NEVER a drain attestation or mutation permission."""
    def __init__(self):self.current=None
    @contextmanager
    def hold(self,cur):
        if self.current is not None:raise PermissionError('Nested private metadata read')
        self.current=object()
        try:yield self.current
        finally:self.current=None
    def check(self,token):
        if token is None or token is not self.current:raise PermissionError('Private read scope absent')


class _SnapshotReader(PolicyAdapter):
    """Reuse exact decoder/custody SQL on provided cursor; mutation forbidden."""
    def _validate_guard(self,guard):
        if type(guard) is not _ReadScope:raise TypeError('Private metadata read scope required')
    def _drained(self,fence):self.guard.check(fence)
    def cas(self,*args,**kwargs):raise PermissionError('Metadata reader cannot mutate policy')


class PrivateRuntimeWiring:
    APPROVAL_TABLE='nexus_pilot_refresh_v1.private_approvals'
    def __init__(self,*,connect,deps,store,vault,payload,user,client_id,env,
                 run_id,custodian_nonce,approved_by,code_hash,deployment_ref,allow_approved_profile=False,changes_enabled=False,enabled=False):
        if enabled is not True or not callable(connect):raise PermissionError('Explicit private wiring required')
        PostgresPilotRefreshFence._owner(custodian_nonce)
        if any(type(v) is not str or not v for v in (run_id,approved_by,user,client_id,deployment_ref)):
            raise PermissionError('Pinned private context required')
        if type(code_hash) is not str or code_hash!=implementation_digest():
            raise PermissionError('Approved implementation digest required')
        self.code_hash,self.deployment_ref=code_hash,deployment_ref
        if type(allow_approved_profile) is not bool:raise PermissionError('Explicit profile selection required')
        self.allow_approved_profile=allow_approved_profile
        self.rows={};self.profiles={};self.readers={}
        if env.get('NEXUS_GOOGLE_CLIENT_ID')!=client_id:raise PermissionError('OAuth client changed')
        self.connect,self.run_id,self.custodian_nonce,self.approved_by,self.env=connect,run_id,custodian_nonce,approved_by,dict(env)
        self.kwargs=dict(deps=deps,store=store,vault=vault,payload=dict(payload),user=user,client_id=client_id,changes_enabled=changes_enabled)
        self.scope=_ReadScope();self.reader=_SnapshotReader(**self.kwargs,guard=self.scope)
        fields=self.reader.fields
        self.read_hash=_binding(VerifiedAccountBinding(fields['clinic_id'],fields['calendar_id'],fields['google_account']),deps.index_key)
        self.write_hash=vault._binding_fields(common.binding_fields(fields))
        self.policy_hash=_digest(deps.index_key,'google-write-policy-binding-v1',[fields[k] for k in common.POLICY_KEYS])
        self.live_check=FencedLiveChecks(connect=connect,clinic_id=fields['clinic_id'],private_user=user,binding_check=self._observe_binding,changes_enabled=changes_enabled,professional_id=fields['professional_id'])
    def _custody(self,cur):
        if implementation_digest()!=self.code_hash:raise PermissionError('Implementation changed')
        cur.execute('SELECT current_user=%s,session_user=current_user',(self.kwargs['user'],))
        if cur.fetchone()!=(True,True):raise PermissionError('Private approval custody mismatch')
        cur.execute('SELECT c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user),'
            'has_table_privilege(%s,c.oid,\'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER\'),'
            'has_any_column_privilege(%s,c.oid,\'SELECT,INSERT,UPDATE,REFERENCES\') '
            'FROM pg_catalog.pg_class c WHERE c.oid=%s::regclass',
            (common.migrate.ROLE,common.migrate.ROLE,self.APPROVAL_TABLE))
        if cur.fetchone()!=(True,False,False):raise PermissionError('Approval custody expanded')
    def _approval(self,cur,owner,*,locking=True):
        PostgresPilotRefreshFence._owner(owner);self._custody(cur)
        cur.execute('SELECT reference,policy_binding_hash,read_binding_hash,write_binding_hash,valid_from,approved_until,'
            'run_opens_at,run_closes_at,read_authorized,write_authorized,revoked,source_ref,config_revision,config_digest,approved_by,code_hash,deployment_ref,minimum_policy_revision,scope_revision,policy_ref,consent_ref,authority_valid_until '
            'FROM '+self.APPROVAL_TABLE+' WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s'
            +(' FOR SHARE' if locking else ''),(self.read_hash,self.run_id,self.custodian_nonce))
        row=cur.fetchone()
        if (row is None or len(row)!=22 or bytes(row[1])!=self.policy_hash or bytes(row[2])!=self.read_hash
                or bytes(row[3])!=self.write_hash or row[10] is not False
                or (not self.allow_approved_profile and tuple(row[11:14])!=PIN)
                or row[14]!=self.approved_by or row[15]!=self.code_hash or row[16]!=self.deployment_ref
                or any(type(row[i]) is not int or row[i]<1 for i in (17,18))):raise PermissionError('Exact finite approval absent')
        if self.rows and self.rows.get(row[0])!=tuple(row):raise PermissionError('Approved row changed')
        self.rows[row[0]]=tuple(row)
        if self.allow_approved_profile:
            profile=PrivatePolicyProfile(row[0],row[15],row[4],row[7],row[21],row[11],row[12],row[13])
            profile.validate();self.profiles[row[0]]=profile
            if row[0] not in self.readers:
                self.readers[row[0]]=_SnapshotReader(**self.kwargs,guard=self.scope,profile=profile)
        a=FiniteRefreshApproval(reference=row[0],group_id=self.read_hash,run_id=self.run_id,owner_nonce=owner,
            custodian_nonce=self.custodian_nonce,policy_binding_hash=self.policy_hash,read_binding_hash=self.read_hash,
            write_binding_hash=self.write_hash,valid_from=row[4],until=row[5],run_opens_at=row[6],run_closes_at=row[7],
            read_authorized=row[8],write_authorized=row[9])
        cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        if self.allow_approved_profile:self.profiles[row[0]].check_time(now)
        else:historical_spec.check_time(now) # None/default remains historical fail-closed TODAY
        a.check(now);return a
    @contextmanager
    def _connection(self):
        conn=self.connect()
        try:
            require_transactional(conn,idle=True)
            yield conn
        finally:
            try:conn.rollback()
            finally:conn.close()
    def _capture(self,cur,a,*,observe=False,readonly=False):
        if self._approval(cur,a.owner_nonce,locking=not observe)!=a:
            raise PermissionError('Finite approval changed')
        with self.scope.hold(cur) as token:
            snapshot=self.readers.get(a.reference,self.reader)._capture_cursor(cur,token,maintenance_observe=observe,readonly=readonly)
        approved=self.rows[a.reference]
        if (snapshot.policy.revision<approved[17] or snapshot.scope_row[0]!=approved[18]
                or snapshot.decoded_policy.policy_ref!=approved[19] or snapshot.decoded_policy.consent_ref!=approved[20]):
            raise PermissionError('Current policy or scope approval mismatch')
        cur.execute('SELECT clock_timestamp()');a.check(cur.fetchone()[0],policy=snapshot.policy)
        if snapshot.policy.valid_until<=a.run_closes_at+timedelta(seconds=60):
            raise PermissionError('WRITE policy must cover full run plus maintenance margin')
        if self._approval(cur,a.owner_nonce,locking=not observe)!=a:
            raise PermissionError('Finite approval changed during snapshot')
        return snapshot
    def approval_factory(self,owner):
        with self._connection() as conn,conn.cursor() as cur:
            a=self._approval(cur,owner)
            self._capture(cur,a) # current principal/policy/config/custody, not just approval row
            return a
    def verify_current(self,cur,a):
        return self._verify_current_policy(cur,a,create_enabled=True)
    def verify_current_create_disabled(self,cur,a):
        # Separate verifier for an explicitly authorized blocked-only coordinator.
        # Not wired to CLI, finite heartbeat or operational readiness.
        return self._verify_current_policy(cur,a,create_enabled=False)
    def _verify_current_policy(self,cur,a,*,create_enabled):
        """READ-only actual gate cursor: no recursive gate snapshot or provider."""
        self.live_check.inspect_journals(cur)
        snapshot=self._capture(cur,a)
        cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        if snapshot.policy.create_authorized is not create_enabled:raise PermissionError('Unexpected CREATE policy')
        if any(c.lock_absent is not True or c.expires_at<=now+timedelta(seconds=120) for c in (snapshot.read,snapshot.write)):
            raise PermissionError('Current credential safety margin unavailable')
        return True
    def inspect_credentials(self,a):
        with self._connection() as conn,conn.cursor() as cur:
            snapshot=self._capture(cur,a)
            return {'read':snapshot.read,'write':snapshot.write}
    def _observe_binding(self,cur,a):
        # During provider I/O a DIFFERENT transaction owns credential row locks.
        # MVCC SELECT only; no FOR SHARE/UPDATE and no false lock-absence claim.
        self._capture(cur,a,observe=True)
    def ports_factory(self,guard,fence,a):
        if a.custodian_nonce!=self.custodian_nonce or a.group_id!=self.read_hash or a.run_id!=self.run_id:
            raise PermissionError('Foreign approved maintenance context')
        adapter=PolicyAdapter(**self.kwargs,guard=guard,profile=self.profiles.get(a.reference))
        conn=self.connect()
        try:return PrivateMaintenancePorts(adapter=adapter,connection=conn,fence=fence,env=self.env,early_refresh=a)
        except Exception:conn.close();raise
    def _claim_execution(self):
        """Consume the exact approval once; no provider before known commit ACK.

        Operational claim fields are deliberately outside the immutable approval
        snapshot. They never loosen approval comparisons or change its authority.
        A duplicate/restart/lost ACK cannot resume or clear this write-once record.
        """
        import secrets
        if getattr(self,'_execution_attempted',False):
            raise PermissionError('Execution already attempted; reconcile privately')
        self._execution_attempted=True
        owner=secrets.token_hex(32)
        if owner==self.custodian_nonce:raise PermissionError('Distinct execution identity required')
        with self._connection() as conn,conn.cursor() as cur:
            self._custody(cur)
            # Exclusive approval-row lock first avoids two FOR SHARE holders
            # deadlocking while upgrading to the single-use CAS below.
            cur.execute('SELECT execution_claim_nonce,execution_claimed_at FROM '+self.APPROVAL_TABLE+
                ' WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s FOR UPDATE',
                (self.read_hash,self.run_id,self.custodian_nonce))
            if cur.fetchone()!=(None,None):
                raise PermissionError('Private execution already consumed or absent')
            a=self._approval(cur,owner)
            self._capture(cur,a)
            cur.execute('UPDATE '+self.APPROVAL_TABLE+
                ' SET execution_claim_nonce=%s,execution_claimed_at=clock_timestamp()'
                ' WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s'
                ' AND execution_claim_nonce IS NULL AND execution_claimed_at IS NULL'
                ' AND reference=%s AND code_hash=%s AND deployment_ref=%s'
                ' AND revoked=FALSE AND read_authorized=TRUE AND write_authorized=TRUE'
                ' AND clock_timestamp()>=valid_from AND clock_timestamp()<approved_until'
                ' RETURNING execution_claim_nonce,execution_claimed_at',
                (owner,self.read_hash,self.run_id,self.custodian_nonce,a.reference,
                 self.code_hash,self.deployment_ref))
            row=cur.fetchone()
            if row is None or len(row)!=2 or row[0]!=owner or cur.fetchone() is not None:
                raise PermissionError('Private execution already consumed or approval changed')
            a.check(row[1])
            if self._approval(cur,owner)!=a:
                raise PermissionError('Approval changed before execution claim commit')
            self._capture(cur,a)
            conn.commit()  # Any exception/lost ACK stops; NEVER read back to resume.
        return owner

    def run(self,*,enabled=False):
        """Fully composed finite private entry point; never auto-run or discover env.

        Uses actual DB approval callbacks and actual private gate. There is no
        caller boolean verifier, invented clock, provider stub, or pin override.
        Tests may patch dependencies externally; operational execution cannot.
        """
        import secrets
        import threading
        import time
        from datetime import datetime,timezone
        from fenced_maintenance import run_finite
        if enabled is not True or threading.current_thread() is not threading.main_thread():
            raise PermissionError('Explicit private main-thread run required')
        phase='claim_execution'
        try:
            self._claim_execution()
            phase='post_claim_approval'
            owner=secrets.token_hex(32) # before first approval transaction
            approved=self.approval_factory(owner)
            phase='gate_construction'
            gate=PostgresPilotRefreshFence(connect=self.connect,group_id=self.read_hash,
                clinic_id=self.reader.fields['clinic_id'],run_id=self.run_id,
                principal=self.kwargs['user'],mode='maintenance',enabled=True)
            return run_finite(gate=gate,approval_factory=self.approval_factory,
                ports_factory=self.ports_factory,live_check=self.live_check,
                verify_current=self.verify_current,inspect_credentials=self.inspect_credentials,
                custodian_nonce=self.custodian_nonce,deadline=approved.run_closes_at,
                clock=lambda:datetime.now(timezone.utc),sleep=time.sleep,enabled=True)
        except Exception:
            return {'status':'RECONCILIATION_REQUIRED_NO_RETRY','stage':phase}

    def run_create_disabled(self,*,enabled=False):
        """One explicitly authorized private renewal, never a heartbeat loop.

        Reuses the protected one-shot DB claim and exact source/profile checks.
        No CLI exposure, authority issuance, old-claim reset or automatic retry.
        A successful return is blocked, not readiness or permission to START.
        """
        import threading
        from fenced_maintenance import run_once
        if enabled is not True or threading.current_thread() is not threading.main_thread():
            raise PermissionError('Explicit private main-thread run required')
        phase='claim_execution'
        try:
            self._claim_execution()  # known COMMIT ACK before any fence/provider
            phase='gate_construction'
            gate=PostgresPilotRefreshFence(connect=self.connect,group_id=self.read_hash,
                clinic_id=self.reader.fields['clinic_id'],run_id=self.run_id,
                principal=self.kwargs['user'],mode='maintenance',enabled=True)
            return run_once(gate=gate,approval_factory=self.approval_factory,
                ports_factory=self.ports_factory,live_check=self.live_check,
                verify_current=self.verify_current,custodian_nonce=self.custodian_nonce,
                enabled=True,keep_create_disabled=True,
                verify_blocked_current=self.verify_current_create_disabled)
        except Exception:
            return {'status':'RECONCILIATION_REQUIRED_NO_RETRY','stage':phase}
