"""LOCAL adapter contract; no concrete custody implementation or entrypoint.

AdministrativeCustody is trusted infrastructure, not a browser/request payload.
There is NO existing signed provider-suspension receipt to manufacture here.
Production use is unavailable until a separately reviewed implementation performs
real authenticated control-plane and DB custody checks. Test doubles are not proof.
"""
from abc import ABC,abstractmethod
from dataclasses import dataclass
from quarantine_plan import plan,classify_completion,HISTORICAL,Observation,nonce
from transaction_guard import require_transactional

class AdministrativeCustody(ABC):
    def allows_historical_access_expiry(self):
        """Default strict; concrete custody may opt in only via verified CLOSE grant."""
        return False

    @abstractmethod
    def authenticate_consume_and_exclude(self,reconciliation_id):
        """Authenticate explicit CLOSE_UNKNOWN_ONLY approval; durably consume its
        distinct reconciliation attempt ONCE with acknowledged commit before
        returning. A new adapter/process must reject consumed or uncertain
        attempts. No existing implementation is supplied here. Verify owner and continuing
        exclusion of worker/supervisor/enrollment/other admins. Return None only
        after real authenticated inspection. Historical screenshot is insufficient."""
    @abstractmethod
    def connect_private(self):
        """Return exact owner connection, idle READ COMMITTED, autocommit False.
        Never discover env/credentials from untrusted inputs."""
    @abstractmethod
    def lock_scope(self,cur):
        """Acquire existing canonical occupancy lock then protected rows/tables in
        documented order, NOWAIT/bounded; verify DB/session/ACL identity. Hold
        exclusion through COMMIT. No durable lease extension or mutation."""
    @abstractmethod
    def observe_locked(self,cur):
        """Read real full preimages/claim/config/AEAD/scopes/journals/evidence and
        DB time under acquired locks. Return (Observation, aware database_now).
        Must not accept caller-supplied assertion booleans/evidence files as proof."""
    @abstractmethod
    def verify_authorized_preimage(self,cur,observation,reconciliation_id):
        """Bind authenticated consumed CLOSE_UNKNOWN_ONLY approval to exact
        group/clinic/run/generation/owner/custodian/old claim, full preimage and
        evidence hashes AND this candidate implementation digest. Return None
        only on exact match. Must run before any fence/audit mutation."""
    @abstractmethod
    def verify_precommit(self,cur,observation,reconciliation_id):
        """Recheck authenticated exclusion/custody, current exact preimages except
        expected CLOSED+audit, claim unchanged, time fresh, one audit, no effects.
        Return None; raise on ambiguity. No provider OAuth/CRUD allowed."""
    @abstractmethod
    def verify_independent_readback(self,reconciliation_id,observation,expected_fence):
        """New authenticated readonly session proves exact fence+audit+old claim,
        unchanged policies/history/credentials and retained exclusion. None or raise.
        A readback never changes uncertain COMMIT into acknowledged success."""

@dataclass(frozen=True)
class Outcome:
    status: str
    stage: str
    operational: bool=False
    retry_allowed: bool=False

class QuarantineAdapter:
    def __init__(self,custody):
        if not isinstance(custody,AdministrativeCustody):raise TypeError('Trusted custody implementation required')
        self.custody=custody
        self.attempted=False
    @staticmethod
    def _none(result):
        if result is not None:raise PermissionError('Verified custody contract unavailable')
    def close_once(self,reconciliation_id):
        if not nonce(reconciliation_id):return Outcome('HELD_REJECTED_NO_RETRY','invalid_reconciliation_id')
        if self.attempted:return Outcome('HELD_ALREADY_ATTEMPTED_NO_RETRY','single_attempt')
        self.attempted=True
        conn=None;cur=None;commit_started=False;commit_ack=False;stage='authenticate_exclusion'
        try:
            self._none(self.custody.authenticate_consume_and_exclude(reconciliation_id))
            stage='private_connection';candidate=self.custody.connect_private()
            # Do not take ownership, rollback OR close a foreign/busy connection.
            require_transactional(candidate,idle=True)
            conn=candidate
            cur=conn.cursor();stage='lock_scope'
            self._none(self.custody.lock_scope(cur))
            cur.execute(LOCK_SQL)
            stage='observe_preimages';observed,now=self.custody.observe_locked(cur)
            if type(observed) is not Observation:raise TypeError('Exact trusted observation required')
            stage='authorize_exact_preimage'
            self._none(self.custody.verify_authorized_preimage(cur,observed,reconciliation_id))
            prepared=plan(observed,reconciliation_id=reconciliation_id,now=now,allow_expired_access=self.custody.allows_historical_access_expiry())
            stage='cas_close_and_audit';cur.execute(prepared.sql,prepared.params)
            if cur.fetchone()!=(reconciliation_id,HISTORICAL,False) or cur.fetchone() is not None:
                raise PermissionError('Exact single CAS and audit result required')
            stage='precommit_revalidation'
            self._none(self.custody.verify_precommit(cur,observed,reconciliation_id))
            stage='commit';commit_started=True;conn.commit();commit_ack=True
            # Readback must not share this transaction/session.
            cur.close();cur=None;conn.close();conn=None
            stage='independent_readback'
            self._none(self.custody.verify_independent_readback(reconciliation_id,observed,prepared.fence_after))
            return Outcome(classify_completion(commit_acknowledged=True,readback_matches=True),'closed_quarantined')
        except BaseException:
            if conn is not None and not commit_started:
                try:conn.rollback()
                except Exception:return Outcome('HELD_ROLLBACK_UNCONFIRMED_NO_RETRY',stage)
            # No rollback/readback/retry can resolve a lost commit ACK here.
            return Outcome('HELD_UNCERTAIN_NO_RETRY' if commit_started else 'HELD_REJECTED_NO_RETRY',stage)
        finally:
            for resource in (cur,conn):
                if resource is not None:
                    try:resource.close()
                    except Exception:pass

# Only the two existing lock-marker tables require a bounded table barrier:
# absent rows cannot be row-locked, and existing enrollment can insert a marker
# before provider I/O without honoring the occupancy advisory lock. All other
# protected records are target-scoped row locks in ConcreteCustody.lock_scope.
LOCK_SQL="""SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='5s';
LOCK TABLE nexus_oauth_v1.enrollment_locks,nexus_google_write_oauth_v1.credential_locks
IN SHARE MODE NOWAIT"""
