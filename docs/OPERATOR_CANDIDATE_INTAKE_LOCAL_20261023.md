# Private candidate intake — local preparation only

Base6e7a8efb0cd31974fe99a16edd1ae518f94eba0d. Isolated worktree
operator_identification_intake. No other worktree, runtime host, database or
remote changed. New adapter/test/doc; minimal core contract extension and one
existing core test assertion were explicitly coordinated with owner/reviewer.

## Contract correction

VerifiedIdentityCandidate now REQUIRES challenge_digest bytes from the validated
core callback. This is intentionally an incompatible constructor change: the old
supervision_reference identifies the supervisor, NOT a unique ceremony. Two
challenges from that supervisor must not accept each other's candidate. The core
fills the digest from its bound supervisor challenge, never browser JSON. Intake
requires exact equality with its server-injected challenge hash before any DB I/O.
Other consumers must be reviewed together; no mixed-version deployment is allowed.

## Minimal persistence reuse

PostgresIdentificationCandidateIntake composes the existing identification store
and its PG transaction, clock, locked supervision, HMAC and AEAD primitives. It
is callable as the already-declared HTTP private sink; no extra queue, public API,
auth framework or fake production implementation is introduced.

Locks follow existing supervisor/challenge then intent ordering. Recheck current
active/revoked state and consumed intent, exact supervisor/challenge/browser
binding and bounded candidate expiry. Fresh DB clock follows locks and INSERT;
expiry/clock regression rolls back. Candidate content is encrypted using distinct
identification-candidate AEAD purpose and challenge locator. No subject/token in
plain columns, no OAuth credentials in candidate. A challenge primary key permits
one intake only: no upsert, retry, replacement or automatic approval.

SCHEMA_SQL adds candidates to the EXISTING identification schema as reviewable
DDL only. Future runtime ACL: INSERT candidates; existing SELECT + minimal lock
UPDATE columns on supervisors/challenges/intents. No UPDATE/DELETE candidates,
no supervisor activation, no owner/broad inherited role. Separate admin retention
must remove expired ciphertext without reviving old challenges. Schema/ACL are
NOT applied here. Cleanup/review tools remain separate trusted operations.

## Durability boundary

Success True follows a definite DB commit and current application deadline. An
uncertain commit or late acknowledgement raises redacted failure with NO retry.
A late failure does not promise rollback: stored review material may exist and
must expire independently. Transaction checks cannot prove storage durability;
PostgreSQL/fsync and deployment guarantees require real tests/operations.

This is intake only, not approval or candidate promotion. There is no public read,
take-for-approval, supervisor issuer, principal or session/grant method. A future
private review/provisioner must authenticate the supervisor, freshly revalidate
revocation/TTL and atomically enforce approval consumption. The old challenge's
one-use semantics must not be bypassed by deleting/recreating its intake row.

## Evidence and remaining gates

16 new scripted DBAPI tests use real AES envelopes, including same-supervisor
cross-challenge rejection, revocation, TTL after lock/after INSERT, unknown/late
commit, duplicate rejection, and explicitly SIMULATED concurrent uniqueness.
They do not execute SQL, prove PostgreSQL ACL/locks or durable rollback. Existing
signed RSA core test now verifies the server-issued challenge digest.

Focused: PYTHONPATH=.:tests python -m unittest test_google_operator_candidate_pg -q
Full local suite expected423 (407 +16), no PG test module selected.
The nine previously prepared real PG tests do NOT cover this new candidate table;
that needs a later focused real-PG extension, not an inflated claim of coverage.
No Google, Render, paid CI, migration, credentials, deployment or publication.
