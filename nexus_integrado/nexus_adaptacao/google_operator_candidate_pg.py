"""Private identification intake using existing PG transactions/AEAD; no approval.

DDL is an artifact only. One instance is bound by the trusted host to one
pre-provisioned challenge/browser. No issuer, reader, promoter or grants API.
"""
from dataclasses import asdict
from datetime import datetime, timezone
from .google_operator_identification import VerifiedIdentityCandidate, _challenge
from .google_operator_identification_pg import PostgresOperatorIdentificationStore
from .google_operator_login_pg import OperatorStorageRejected, _hash
from .google_operator_login_http import _aware

SCHEMA_SQL = '''
CREATE TABLE nexus_identification_v1.candidates (
 challenge_hash BYTEA PRIMARY KEY REFERENCES nexus_identification_v1.challenges(challenge_hash),
 supervisor_hash BYTEA NOT NULL REFERENCES nexus_identification_v1.supervisors(supervisor_hash),
 verified_at TIMESTAMPTZ NOT NULL, expires_at TIMESTAMPTZ NOT NULL,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL,
 CHECK(expires_at > verified_at),
 CHECK(expires_at <= verified_at + INTERVAL '300 seconds')
);
CREATE INDEX identification_candidates_expiry ON nexus_identification_v1.candidates(expires_at);
'''


class PostgresIdentificationCandidateIntake:
    """Callable sink only: one insert per challenge, no upsert/retry or grant.

    Candidate is trusted output of the official-verifier core, NOT a public JSON
    input. Revalidating its shape cannot itself prove a Google signature.
    Candidate fields and authority are rechecked against locked live supervision.
    """
    def __init__(self, *, identification_store, challenge_digest, browser_digest,
                 clock=lambda: datetime.now(timezone.utc)):
        if type(identification_store) is not PostgresOperatorIdentificationStore or not callable(clock):
            raise ValueError('Existing identification store and trusted clock required')
        _hash(challenge_digest); _hash(browser_digest)
        self._store, self._clock = identification_store, clock
        self._challenge, self._browser = challenge_digest, browser_digest

    def __repr__(self):
        return 'PostgresIdentificationCandidateIntake(<private dependencies>)'

    def __call__(self, candidate):
        try:
            now = self._clock()
            if (type(candidate) is not VerifiedIdentityCandidate
                    or type(candidate.challenge_digest) is not bytes
                    or candidate.challenge_digest != self._challenge
                    or candidate.operator_authenticated is not False
                    or candidate.administrator_authorized is not False
                    or candidate.issuer not in ('accounts.google.com', 'https://accounts.google.com')
                    or type(candidate.subject) is not str or not 1 <= len(candidate.subject) <= 255
                    or any(ord(c) < 33 or ord(c) > 126 for c in candidate.subject)
                    or not _aware(now) or not _aware(candidate.verified_at)
                    or not _aware(candidate.expires_at)
                    or not candidate.verified_at <= now < candidate.expires_at
                    or (candidate.expires_at-candidate.verified_at).total_seconds() > 300):
                raise ValueError()
            storage = self._store._storage
            with storage._tx() as cur:
                row, approval = self._store._locked_challenge(cur, self._challenge, self._browser)
                # Same s/c -> intent order as identification callback; all clocks
                # relevant to writes are refreshed after potentially blocking locks.
                cur.execute('SELECT expires_at,claimed_at FROM nexus_identification_v1.intents '
                    'WHERE challenge_hash=%s FOR UPDATE', (self._challenge,))
                intent = cur.fetchone()
                if intent is None or intent[1] is None or not _aware(intent[0]):
                    raise ValueError()
                deadline = min(candidate.expires_at, approval.expires_at, intent[0])
                fresh = storage._now(cur, now, deadline)
                _challenge(approval, self._challenge, self._browser, fresh)
                if (row[2] is not False or row[3] is None or row[7] is not True
                        or candidate.supervision_reference != approval.reference
                        or not approval.created_at <= candidate.verified_at
                        or candidate.expires_at > min(approval.expires_at, intent[0])):
                    raise ValueError()
                envelope = storage._seal('identification-candidate', self._challenge, asdict(candidate))
                cur.execute('INSERT INTO nexus_identification_v1.candidates '
                    '(challenge_hash,supervisor_hash,verified_at,expires_at,key_id,nonce,ciphertext) '
                    'VALUES (%s,%s,%s,%s,%s,%s,%s)',
                    (self._challenge, bytes(row[8]), candidate.verified_at, candidate.expires_at, *envelope))
                storage._now(cur, fresh, deadline)
            # A late or uncertain acknowledgement cannot report success. A late
            # commit may have persisted review material; never retry/auto-approve.
            final = self._clock()
            if not _aware(final) or not now <= final < deadline:
                raise ValueError()
            return True
        except Exception:
            raise OperatorStorageRejected('Private identification intake unavailable; reconcile uncertain writes') from None
