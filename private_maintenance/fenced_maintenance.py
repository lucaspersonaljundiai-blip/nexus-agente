"""Private main-thread fenced integration. Default OFF; no CLI/env discovery.

Historical package pins/expiry and existing journals_empty are UNCHANGED.
This does not issue approval or make old deployment evidence current.
Gate mutations must be durable group-wide CAS operations, not process booleans.
"""
from safe_diagnostics import safe_fields, elapsed, reason
import secrets
import threading
import time
from datetime import timedelta
from policy_adapter import DrainGuard
from private_ports import PrivateMaintenancePorts
from finite_refresh import FiniteRefreshApproval
from maintenance import maintain
from transaction_guard import require_transactional


class FencedMaintenanceGuard(DrainGuard):
    """Current durable REFRESHING capability plus independent live binding checks.

    live_check(approval) must verify current authenticated custody/principal,
    policies, exact READ/WRITE binding and affected unresolved journal state.
    A None return is contract success, not proof a user can manufacture.
    """
    def __init__(self,*,gate,approval,generation,live_check):
        if type(approval) is not FiniteRefreshApproval or type(generation) is not int or generation<0 or not callable(live_check):
            raise PermissionError('Exact fenced maintenance dependencies required')
        self.gate,self.approval,self.generation,self.live_check=gate,approval,generation,live_check
        self.capability=object()
    def assert_current(self,fence):
        if fence is not self.capability:raise PermissionError('Foreign refresh capability')
        before=self.gate.snapshot()
        self._check(before)
        if self.live_check(self.approval) is not None:raise PermissionError('Live binding proof unavailable')
        after=self.gate.snapshot();self._check(after)
        if any(before[k]!=after[k] for k in ('group_id','run_id','generation','owner_nonce','until','state')):
            raise PermissionError('Fence changed during live verification')
    def _check(self,row):
        a=self.approval
        if (type(row) is not dict or row.get('group_id')!=a.group_id or row.get('run_id')!=a.run_id
                or row.get('owner_nonce')!=a.owner_nonce or row.get('generation')!=self.generation
                or type(row.get('generation')) is not int or row.get('state')!='REFRESHING'
                or type(row.get('inflight')) is not int or row['inflight']!=0
                or row.get('until') is None
                or not row['database_now']<row['until']<=min(a.until,a.run_closes_at)):
            raise PermissionError('Current exclusive drained fence required')
        a.check(row['database_now'])


class FencedLiveChecks:
    """Read-only scoped journal inspection with custody and binding callbacks.

    Does NOT clear terminal or unknown history. New logic separate from legacy
    journals_empty; only exact terminal CREATE states may coexist with refresh.
    Scope is conservatively the entire approved clinic. Other group producers
    must also be held by the durable gate and audited binding_check below.
    """
    TABLES=('public.trinity_test_booking_claim','public.nexus_family_calendar_writes')
    def __init__(self,*,connect,clinic_id,private_user,binding_check,changes_enabled=False,professional_id=None):
        if not callable(connect) or not callable(binding_check) or any(type(v) is not str or not v for v in (clinic_id,private_user)):
            raise PermissionError('Private live check dependencies required')
        if type(changes_enabled) is not bool:raise PermissionError('Explicit changes profile required')
        if changes_enabled and (type(professional_id) is not str or not professional_id):raise PermissionError('Exact change professional required')
        self.changes_enabled,self.professional=changes_enabled,professional_id
        self.connect,self.clinic,self.user,self.binding_check=connect,clinic_id,private_user,binding_check
    def __call__(self,approval):
        conn=self.connect()
        try:
            require_transactional(conn,idle=True)
            with conn.cursor() as cur:
                cur.execute('SELECT current_user=%s,session_user=current_user', (self.user,))
                if cur.fetchone()!=(True,True):raise PermissionError('Private journal custody mismatch')
                self.inspect_journals(cur)
                if self.binding_check(cur,approval) is not None:
                    raise PermissionError('Live refresh binding unavailable')
                # Credential lock ownership is checked by the actual supplied
                # renewer under FOR UPDATE. Its OWN committed marker must remain
                # present through provider I/O; checking global lock absence here
                # would reject legitimate refresh and must never clear markers.
                cur.execute('SELECT clock_timestamp()');approval.check(cur.fetchone()[0])
        finally:
            try:conn.rollback()
            finally:conn.close()

    def inspect_journals(self,cur):
        for table in self.TABLES+(('morpheus_changes_v1.operations','morpheus_changes_v1.bookings') if self.changes_enabled else ()):
            # Explicit owner verification; missing relation/ACL fails.
            cur.execute('SELECT c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user) '
                'FROM pg_catalog.pg_class c WHERE c.oid=%s::regclass',(table,))
            if cur.fetchone()!=(True,):raise PermissionError('Journal owner mismatch')
        for table in self.TABLES:
            cur.execute('SELECT NOT EXISTS(SELECT 1 FROM '+table+' WHERE clinic_id=%s '
                "AND (state IS NULL OR state NOT IN ('applied','conflict','rejected')))",(self.clinic,))
            if cur.fetchone()!=(True,):raise PermissionError('Affected CREATE requires reconciliation')
        if self.changes_enabled:
            cur.execute("SELECT NOT EXISTS(SELECT 1 FROM morpheus_changes_v1.operations WHERE clinic=%s AND (state IS NULL OR state NOT IN ('applied','conflict','rejected')))",(self.clinic,))
            if cur.fetchone()!=(True,):raise PermissionError('Affected change requires reconciliation')
            cur.execute('SELECT NOT EXISTS(SELECT 1 FROM morpheus_changes_v1.bookings WHERE clinic=%s AND pending IS NOT NULL)',(self.clinic,))
            if cur.fetchone()!=(True,):raise PermissionError('Pending booking holds require reconciliation')
        if self.changes_enabled:
            from nexus_adaptacao.pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction
            # Reuse the exact projection's own advisory lock and validation;
            # acquire before policy/principal row locks. Never mutate any hold.
            read_occupancy_v3_in_transaction(cur,clinic_id=self.clinic,
                professional_id=self.professional,enabled=True)


def run_once(*,gate,approval_factory,ports_factory,live_check,verify_current,custodian_nonce,enabled=False,keep_create_disabled=False,verify_blocked_current=None):
    """One private attempt; no daemon, retry, scheduler or automatic credentials.

    owner_nonce is generated before approval callback/ANY gate transaction.
    approval_factory must read already-approved finite authority, never create it.
    ports_factory returns the actual PrivateMaintenancePorts with supplied guard.
    On ambiguity do NOT repeat; use gate.snapshot read-only and reconciliation.
    """
    if enabled is not True or threading.current_thread() is not threading.main_thread():
        raise PermissionError('Explicit private main-thread execution required')
    if not all(callable(v) for v in (approval_factory,ports_factory,live_check,verify_current)):
        raise PermissionError('Private integration incomplete')
    if type(keep_create_disabled) is not bool or (keep_create_disabled and not callable(verify_blocked_current)):
        raise PermissionError('Explicit blocked verifier required')
    from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
    PostgresPilotRefreshFence._owner(custodian_nonce)
    owner=secrets.token_hex(32)  # before first externally supplied callback
    claimed=False;unknown_attempted=False;ports=None
    cycle_started=time.monotonic();phase="fenced_private_attempt";failure_details=None
    try:
        approval=approval_factory(owner)
        if (type(approval) is not FiniteRefreshApproval or approval.owner_nonce!=owner
                or approval.custodian_nonce!=custodian_nonce):
            raise PermissionError('Exact finite owner approval required')
        before=gate.snapshot()
        approval.check(before['database_now'])
        if (before['group_id']!=approval.group_id or before['run_id']!=approval.run_id
                or before['closes_at']!=approval.run_closes_at or before['opens_at']!=approval.run_opens_at
                or before['authority_until']<approval.until):
            raise PermissionError('Finite approval does not bind current gate')
        phase="fence_pause_drain"
        paused=gate.pause(owner)
        # Poll READ-ONLY while admitted work finishes. Never repeat a fence
        # mutation or delete/reap an uncertain operation. DB and monotonic bounds.
        wait_started=time.monotonic()
        observation=paused
        while True:
            if (observation['state']!='DRAINING' or observation['owner_nonce']!=owner
                    or observation['generation']!=paused['generation']
                    or type(observation['inflight']) is not int or observation['inflight']<0
                    or not observation['database_now']<observation['until']
                    or time.monotonic()-wait_started>=60):
                raise PermissionError('Drain deadline or ownership unavailable')
            if observation['inflight']==0:break
            time.sleep(min(.05,(observation['until']-observation['database_now']).total_seconds()))
            observation=gate.snapshot()
        drained=gate.acknowledge_drained(owner)
        if (drained['state']!='DRAINED' or drained['generation']!=paused['generation']
                or drained['owner_nonce']!=owner):raise PermissionError('Drain acknowledgment mismatch')
        phase="fence_claim_refresh"
        ack=gate.claim_refresh(owner,drained['generation']);claimed=True
        guard=FencedMaintenanceGuard(gate=gate,approval=approval,generation=ack['generation'],live_check=live_check)
        guard.assert_current(guard.capability)
        ports=ports_factory(guard,guard.capability,approval)
        if type(ports) is not PrivateMaintenancePorts or ports.early_refresh is not approval:
            raise PermissionError('Concrete private maintenance ports required')
        result=maintain(ports,early_refresh=approval,keep_create_disabled=keep_create_disabled)
        accepted=(('RENEWED_CREATE_DISABLED','NO_RENEWAL_NEEDED_CREATE_DISABLED') if keep_create_disabled else ('RENEWED_CREATE_RESTORED_PAUSED','NO_RENEWAL_NEEDED_PAUSED'))
        if result.status not in accepted:
            phase=result.stage
            failure_details=safe_fields({'category':result.category,'reason':result.reason})
            unknown_attempted=True
            gate.mark_unknown(owner)
            return {'status':'RECONCILIATION_REQUIRED_NO_RETRY','stage':result.stage,**safe_fields({'category':result.category,'reason':result.reason}),**elapsed(cycle_started)}
        if keep_create_disabled:
            phase="fence_finalize_blocked"
            guard.assert_current(guard.capability)
            # resume clears readiness atomically. RUNNING without readiness is
            # not admissible: operation() requires a fresh attestation. Never
            # call attest_ready in this mode; final verifier requires CREATE off.
            generation=gate.resume(owner,ack['generation'],lambda cur:verify_blocked_current(cur,approval))
            return {'status':'CREATE_DISABLED_NOT_READY','generation':generation,'ready':False,'create_enabled':False,'stage':phase,**elapsed(cycle_started)}
        phase="fence_resume"
        guard.assert_current(guard.capability)
        resumed=gate.resume(owner,ack['generation'],lambda cur:verify_current(cur,approval))
        # A lost resume acknowledgment never reaches this heartbeat. Admission
        # remains blocked after resume until this separate ACKed attestation.
        phase="fence_readiness"
        ready=gate.attest_ready(custodian_nonce,lambda cur:verify_current(cur,approval))
        return {'status':'RESUMED_VERIFIED','generation':resumed,'ready_until':ready}
    except Exception as exc:
        if claimed and not unknown_attempted:
            unknown_attempted=True
            try:gate.mark_unknown(owner)
            except Exception:pass # uncertain fence mutation is never retried
        return {'status':'RECONCILIATION_REQUIRED_NO_RETRY','stage':phase,**(failure_details if failure_details is not None else safe_fields({'reason':reason(exc)})),**elapsed(cycle_started)}
    finally:
        if type(ports) is PrivateMaintenancePorts:
            try:ports.close()
            except Exception:pass


def run_finite(*,gate,approval_factory,ports_factory,live_check,verify_current,
               inspect_credentials,custodian_nonce,deadline,clock,sleep,enabled=False):
    """Explicit finite MAIN-thread owner loop; no daemon/service/automatic grant.

    Trusted callbacks must read actual approved bindings, policy/custody and
    credentials. inspect_credentials(approval) returns the package's two
    Credential DTOs, never bearer material. verify_current(cursor,approval) is
    provider-free inside gate locks and proves current approval/readiness.
    A clock/sleep callback is injectable for offline virtual-time acceptance;
    operational custody must supply a synchronized trusted UTC clock.
    Default denied. A failure stops permanently: restarting is a NEW reviewed
    attempt, not an unknown-outcome retry. No maintenance lock is removed here.
    """
    from maintenance import Credential
    from finite_refresh import aware
    from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
    if enabled is not True or threading.current_thread() is not threading.main_thread():
        raise PermissionError('Explicit finite private main-thread execution required')
    if not all(callable(v) for v in (approval_factory,ports_factory,live_check,verify_current,inspect_credentials,clock,sleep)):
        raise PermissionError('Finite private integration incomplete')
    PostgresPilotRefreshFence._owner(custodian_nonce);aware(deadline)
    previous=aware(clock());identities=None;cycles=0;heartbeats=0
    phase='finite_time_guard'
    try:
        if not previous<deadline<=previous+timedelta(hours=2,minutes=15):
            raise PermissionError('Two-hour run plus at most fifteen-minute preparation required')
        while True:
            now=aware(clock())
            if now<previous:raise PermissionError('Private clock rollback')
            previous=now
            if now>=deadline:
                return {'status':'FINITE_RUN_ENDED','cycles':cycles,'heartbeats':heartbeats,'stage':phase}
            # An owner nonce exists before callback or DB I/O. This one is only
            # for metadata; run_once generates its distinct renewal-attempt owner.
            metadata_owner=secrets.token_hex(32)
            phase='loop_approval'
            a=approval_factory(metadata_owner)
            if (type(a) is not FiniteRefreshApproval or a.owner_nonce!=metadata_owner
                    or a.custodian_nonce!=custodian_nonce or a.run_closes_at!=deadline
                    or a.until!=deadline):raise PermissionError('Approved full-run authority required')
            a.check(now)
            phase='gate_snapshot'
            row=gate.snapshot()
            a.check(row['database_now'])
            if (row['group_id']!=a.group_id or row['run_id']!=a.run_id or row['closes_at']!=deadline
                    or row['opens_at']!=a.run_opens_at or row['closes_at']-row['opens_at']!=timedelta(hours=2)
                    or row['database_now']<row['opens_at']-timedelta(minutes=15)
                    or row['authority_until']<deadline or row['state']!='RUNNING'
                    or row.get('custodian_nonce') not in (None,custodian_nonce)):
                raise PermissionError('Current run or custodian changed')
            phase='credential_metadata'
            credentials=inspect_credentials(a)
            if type(credentials) is not dict or set(credentials)!={'read','write'}:
                raise PermissionError('Current exact credential metadata required')
            current={}
            for kind,c in credentials.items():
                if (type(c) is not Credential or c.lock_absent is not True
                        or type(c.identity) is not tuple or not c.identity):
                    raise PermissionError('Unresolved credential or identity')
                aware(c.expires_at);current[kind]=c.identity
            if identities is None:identities=current
            elif identities!=current:raise PermissionError('Credential binding changed')
            # Provider access is never made by a heartbeat. If due, run a single
            # actual package maintenance cycle under durable pause/drain/claim.
            due=any(c.expires_at<=row['database_now']+timedelta(seconds=180)
                    and c.expires_at<=deadline+timedelta(seconds=120) for c in credentials.values())
            if due:
                phase='refresh_cycle'
                result=run_once(gate=gate,approval_factory=approval_factory,ports_factory=ports_factory,
                    live_check=live_check,verify_current=verify_current,custodian_nonce=custodian_nonce,enabled=True)
                if result['status']!='RESUMED_VERIFIED':
                    allowed_stages={'fence_pause_drain','fence_claim_refresh','fence_resume','fence_readiness','pause_and_drain','precheck','disable_create_cas','renew_read','renew_write','verify_both','restore_create_cas','verify_restore','fenced_private_attempt'}
                    failure_stage=result.get('stage')
                    if type(failure_stage) is str and failure_stage in allowed_stages:phase=failure_stage
                    return {'status':'RECONCILIATION_REQUIRED_NO_RETRY','cycles':cycles,'heartbeats':heartbeats,'stage':phase,**safe_fields(result)}
                cycles+=1
            else:
                phase='heartbeat'
                gate.attest_ready(custodian_nonce,lambda cur:verify_current(cur,a))
                heartbeats+=1
            # Re-read time after I/O. No sleeping through a credential deadline.
            after=aware(clock())
            if after<now:raise PermissionError('Private clock rollback')
            previous=after
            if after>=deadline:
                return {'status':'FINITE_RUN_ENDED','cycles':cycles,'heartbeats':heartbeats,'stage':phase}
            sleep(min(10.0,(deadline-after).total_seconds()))
    except Exception:
        # No mutation retry, no generic cleanup or fake success. Heartbeat
        # naturally expires within 30s; any claimed refresh remains fenced.
        return {'status':'RECONCILIATION_REQUIRED_NO_RETRY','cycles':cycles,'heartbeats':heartbeats,'stage':phase}
