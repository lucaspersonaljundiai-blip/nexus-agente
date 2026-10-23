# Private bootstrap reconstruction — local only

Base: local 47f08675f82b063eff716e4532b5ef50d4eeb90a. The private approval
adapter's base blob f1a418629abffe2697d78c8ac2b769cdddcd04a2 matches published
497795504ededb99b8a806c8f2c4ac0ba300681e. This is a partial local snapshot;
never publish its complete tree over the remote host.

`PrivateCandidateApprovalStore.load_bootstrap` reconstructs the encrypted,
previously human-approved SupervisedFirstAdmin using an internal approval ID,
challenge/browser digests and supervisor reference. All arguments must come
from authenticated PRIVATE administrative context, not URL/query/form/env or
public endpoints. No new HTTP endpoint or runtime injection is included.

It requires actual READ COMMITTED, locks supervisor/challenge then bootstrap,
checks current active/revoked/claimed status, exact mapping and candidate
supervisor, mapping revocation, bootstrap consumption, encrypted identity and
expiry, candidate/challenge expiry bounds, fresh DB clock after locks and clock
after transaction acknowledgement. Missing/damaged/late results fail closed.
Only SELECT/SHOW is issued; row locks are not authority or consumption.

This returns a snapshot, NOT authorization, NOT an operator session. The existing
commit_login must re-read, compare, check deadlines and atomically consume the
bootstrap. Revocation/competing consumption after loading invalidates that later
commit. No automatic retry on database or acknowledgement failure. Repeated
loading does not extend TTL or reserve an approval. Existing sessions are not
revoked by supervisor revocation, as already documented in the base adapter.

No schema or ACL changes: the separate administrative connection already needs
SELECT on these tables and the existing column-scoped UPDATE privileges needed
for FOR UPDATE. Runtime receives no new privileges. No credentials, real admin,
grants, provisioning, DDL execution, host enablement, deploy or publication.

Offline ScriptDB + real AEAD tests cover reconstruction, exact query bindings,
revocation/consumption, expiry/clocks, corrupted ciphertext, wrong identity,
isolation rejection, SQL/commit failure, and existing commit_login positive and
negative controls after loading. Revocation-after-load tests simulate the stored
consumed_at effect of the separately reviewed revocation transaction; they do not
claim to execute concurrent PostgreSQL or the revocation transaction itself.

Remaining operational gates: authenticated supervisor and Android pairing/delivery
channel; explicit administrator and Calendar-link authority decision; reviewed
private wiring of this loaded object to the existing login constructor; real
PostgreSQL coverage of this new read/lock query; authorized configuration/deploy.
The loader alone does not close any of those gates.

Reproduce focused tests from nexus_integrado:
PYTHONPATH=.:tests ../../operator_session_pr63/.venv/bin/python -m unittest test_google_operator_candidate_approval_pg -q

Validation: 25 focal tests PASS (17 existing + 8 new). The established partial
snapshot selection of 34 offline modules passes 479 tests, zero skips. Full
35-module offline discovery attempted 479 entries and had one import error:
test_google_oauth_mock_activation needs google_clinic_reader, absent from this
partial snapshot. That module is explicitly excluded from the 479 claim, not
silently counted as passing. All *_real suites remain unexecuted. Full host
startup tests use the existing hash-pinned host_startup_verified_dependencies
fallback for seven missing host dependencies; this is not full-tree validation.

Review fixes: expiry-after-load negative control now reaches the actual DB clock;
approval IDs reuse existing _text validation (including spaces and length512),
with promotion-to-loader roundtrips. No narrowing of existing stored contracts.
