"""Private administrative candidate -> bootstrap transaction; never an HTTP API.

Requires a separately authorized administrative connection and human-approved
SupervisedFirstAdmin. Construction/arguments do not authenticate a supervisor.
No runtime grants, migrations, credentials, principal or session are created here.
"""
from dataclasses import asdict
from datetime import datetime, timezone
from .google_operator_identification import _challenge, VerifiedIdentityCandidate
from .google_operator_identification_pg import PostgresOperatorIdentificationStore
from .google_operator_login import SupervisedFirstAdmin, _aware, _text
from .google_operator_login_pg import OperatorStorageRejected, _date, _hash, _approval

# Review artifact only. Existence of this unique mapping means candidate consumed.
# Preserve candidate ciphertext and an immutable approval link for reconciliation.
SCHEMA_SQL = '''
CREATE TABLE nexus_identification_v1.candidate_approvals (
 challenge_hash BYTEA PRIMARY KEY REFERENCES nexus_identification_v1.candidates(challenge_hash),
 supervisor_hash BYTEA NOT NULL REFERENCES nexus_identification_v1.supervisors(supervisor_hash),
 approval_hash BYTEA UNIQUE NOT NULL REFERENCES nexus_operator_v1.bootstrap(approval_hash),
 approved_at TIMESTAMPTZ NOT NULL, revoked_at TIMESTAMPTZ
);
CREATE INDEX candidate_approvals_supervisor ON nexus_identification_v1.candidate_approvals(supervisor_hash);
'''


class PrivateCandidateApprovalStore:
    """Only a trusted private administrator may call this adapter.

    It cannot establish the caller's authority: the authenticated administrative
    channel is still missing. Never inject this object into public HTTP runtime.
    Calls are fail-closed and non-retrying, including lost/late commit receipts.
    """
    def __init__(self, *, administrative_store, clock=lambda: datetime.now(timezone.utc)):
        if type(administrative_store) is not PostgresOperatorIdentificationStore or not callable(clock):
            raise ValueError('Private administrative dependencies required')
        self._store, self._clock = administrative_store, clock

    def __repr__(self): return 'PrivateCandidateApprovalStore(<private dependencies>)'

    @staticmethod
    def _require_read_committed(cur):
        # Check the ACTUAL transaction before taking a snapshot/authority locks.
        # A repeatable snapshot could miss a promotion committed while revocation
        # waits for the supervisor lock; do not silently change caller semantics.
        cur.execute('SHOW transaction_isolation')
        if cur.fetchone() != ('read committed',): raise ValueError()

    def promote(self, *, challenge_digest, browser_digest, supervisor_reference, approval):
        """Consume exactly one candidate and persist an externally approved bootstrap.

        Approval identity/clinic/calendar are supplied by an authenticated human
        reviewer, NOT inferred from the first candidate or from browser inputs.
        Expiry never exceeds the original identification authority window.
        """
        try:
            _hash(challenge_digest); _hash(browser_digest)
            now=self._clock()
            if (type(approval) is not SupervisedFirstAdmin or not _aware(now)
                    or not now < approval.expires_at
                    or type(supervisor_reference) is not str or not 1<=len(supervisor_reference)<=128):
                raise ValueError()
            storage=self._store._storage
            with storage._tx() as cur:
                self._require_read_committed(cur)
                row, supervision=self._store._locked_challenge(cur,challenge_digest,browser_digest)
                cur.execute('SELECT supervisor_hash,verified_at,expires_at,key_id,nonce,ciphertext '
                    'FROM nexus_identification_v1.candidates WHERE challenge_hash=%s',
                    (challenge_digest,))
                candidate=cur.fetchone()
                if candidate is None: raise ValueError()
                fresh=storage._now(cur,now,min(supervision.expires_at,approval.expires_at))
                _challenge(supervision,challenge_digest,browser_digest,fresh)
                if (row[2] is not False or row[3] is None or row[7] is not True
                        or supervision.reference!=supervisor_reference
                        or bytes(candidate[0])!=bytes(row[8])): raise ValueError()
                data=storage._open('identification-candidate',challenge_digest,candidate[3:])
                if type(data) is not dict or set(data)!=set(VerifiedIdentityCandidate.__dataclass_fields__): raise ValueError()
                verified,expires=_date(data['verified_at']),_date(data['expires_at'])
                if (data['supervision_reference']!=supervisor_reference
                        or type(data['challenge_digest']) is not str
                        or _hash(bytes.fromhex(data['challenge_digest']))!=challenge_digest
                        or data['issuer'] not in ('accounts.google.com','https://accounts.google.com')
                        or data['subject']!=approval.expected_subject
                        or type(data['subject']) is not str or not 1<=len(data['subject'])<=255
                        or any(ord(c)<33 or ord(c)>126 for c in data['subject'])
                        or data['operator_authenticated'] is not False
                        or data['administrator_authorized'] is not False
                        or verified!=candidate[1] or expires!=candidate[2]
                        or not supervision.created_at<=verified<=fresh<approval.expires_at<=expires<=supervision.expires_at
                        or (expires-verified).total_seconds()>300): raise ValueError()
                # A new statement after the supervisor/challenge locks observes a committed
                # competing promotion; UNIQUE also protects against a race.
                cur.execute('SELECT approval_hash FROM nexus_identification_v1.candidate_approvals '
                    'WHERE challenge_hash=%s',(challenge_digest,))
                if cur.fetchone() is not None: raise ValueError()
                approval_hash=storage._index('approval',[approval.approval_id])
                envelope=storage._seal('operator-bootstrap',approval_hash,asdict(approval))
                cur.execute('INSERT INTO nexus_operator_v1.bootstrap '
                    '(approval_hash,expires_at,key_id,nonce,ciphertext) VALUES (%s,%s,%s,%s,%s)',
                    (approval_hash,approval.expires_at,*envelope))
                cur.execute('INSERT INTO nexus_identification_v1.candidate_approvals '
                    '(challenge_hash,supervisor_hash,approval_hash,approved_at) VALUES (%s,%s,%s,clock_timestamp())',
                    (challenge_digest,bytes(row[8]),approval_hash))
                storage._now(cur,fresh,approval.expires_at)
            final=self._clock()
            if not _aware(final) or not fresh<=final<approval.expires_at: raise ValueError()
            return True
        except Exception:
            raise OperatorStorageRejected('Private approval unavailable; reconcile uncertain writes') from None

    def load_bootstrap(self, *, approval_id, challenge_digest, browser_digest,
                       supervisor_reference):
        """Reconstruct a pending approval for a trusted PRIVATE caller only.

        All references come from authenticated administrative context, never HTTP
        inputs. This reads/locks existing rows but creates/consumes no authority.
        A returned value is only a snapshot: commit_login MUST independently
        revalidate and consume the bootstrap in its existing atomic transaction.
        """
        try:
            _hash(challenge_digest); _hash(browser_digest)
            now=self._clock()
            if (not _aware(now) or not _text(approval_id)
                    or type(supervisor_reference) is not str
                    or not 1<=len(supervisor_reference)<=128): raise ValueError()
            storage=self._store._storage
            approval_hash=storage._index('approval',[approval_id])
            with storage._tx() as cur:
                self._require_read_committed(cur)
                row,supervision=self._store._locked_challenge(cur,challenge_digest,browser_digest)
                current=storage._now(cur,now,supervision.expires_at)
                _challenge(supervision,challenge_digest,browser_digest,current)
                if (row[2] is not False or row[3] is None or row[7] is not True
                        or supervision.reference!=supervisor_reference): raise ValueError()
                cur.execute('SELECT a.revoked_at,a.approved_at,c.expires_at,'
                    'b.expires_at,b.consumed_at,b.key_id,b.nonce,b.ciphertext '
                    'FROM nexus_identification_v1.candidate_approvals a '
                    'JOIN nexus_identification_v1.candidates c ON c.challenge_hash=a.challenge_hash '
                    'JOIN nexus_operator_v1.bootstrap b ON b.approval_hash=a.approval_hash '
                    'WHERE a.challenge_hash=%s AND a.supervisor_hash=%s '
                    'AND c.supervisor_hash=a.supervisor_hash AND a.approval_hash=%s FOR UPDATE OF b',
                    (challenge_digest,bytes(row[8]),approval_hash))
                pending=cur.fetchone()
                if pending is None: raise ValueError()
                approval=_approval(storage._open('operator-bootstrap',approval_hash,pending[5:]))
                if (pending[0] is not None or pending[4] is not None
                        or approval.approval_id!=approval_id or approval.expires_at!=pending[3]
                        or not supervision.created_at<=pending[1]<=current<approval.expires_at
                        or not approval.expires_at<=pending[2]<=supervision.expires_at): raise ValueError()
                fresh=storage._now(cur,current,approval.expires_at)
            final=self._clock()
            if not _aware(final) or not fresh<=final<approval.expires_at: raise ValueError()
            return approval
        except Exception:
            raise OperatorStorageRejected('Private bootstrap unavailable') from None

    def revoke_supervisor(self, *, supervisor_reference):
        """Disable supervision and pending mapped bootstraps in one transaction.

        Concurrent login serializes on bootstrap rows. Login committed before
        revocation may already have created a principal/session: NOT revoked by
        this method. Those require separately authorized account deactivation.
        Never reactivate old challenges or remove consumption mappings.
        """
        try:
            now=self._clock()
            if (not _aware(now) or type(supervisor_reference) is not str
                    or not 1<=len(supervisor_reference)<=128): raise ValueError()
            storage=self._store._storage
            supervisor=storage._index('identification-supervisor',[supervisor_reference])
            with storage._tx() as cur:
                self._require_read_committed(cur)
                # Serializes with _locked_challenge in promotion/identification.
                cur.execute('SELECT active FROM nexus_identification_v1.supervisors '
                    'WHERE supervisor_hash=%s FOR UPDATE',(supervisor,))
                if cur.fetchone() is None: raise ValueError()
                fresh=storage._now(cur,now)
                cur.execute('UPDATE nexus_identification_v1.supervisors SET active=FALSE WHERE supervisor_hash=%s',(supervisor,))
                cur.execute('UPDATE nexus_identification_v1.challenges SET revoked=TRUE WHERE supervisor_hash=%s',(supervisor,))
                # commit_login locks and rechecks consumed_at; already consumed
                # rows remain unchanged. No deletion means no replay resurrection.
                cur.execute('UPDATE nexus_operator_v1.bootstrap b SET consumed_at=clock_timestamp() '
                    'FROM nexus_identification_v1.candidate_approvals a '
                    'WHERE a.approval_hash=b.approval_hash AND a.supervisor_hash=%s AND b.consumed_at IS NULL',(supervisor,))
                cur.execute('UPDATE nexus_identification_v1.candidate_approvals '
                    'SET revoked_at=clock_timestamp() WHERE supervisor_hash=%s AND revoked_at IS NULL',(supervisor,))
                storage._now(cur,fresh)
            final=self._clock()
            if not _aware(final) or final<fresh: raise ValueError()
            return True
        except Exception:
            raise OperatorStorageRejected('Private revocation unavailable; reconcile uncertain writes') from None
