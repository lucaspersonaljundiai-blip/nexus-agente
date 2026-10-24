# ChangeStore origin-release compatibility decision

24 October 2026. Addendum to c69f0f0; responds to PR87 comments 6382740169,
6382753271 and 6382763185. Morpheus technical acceptance, not runtime activation.

Accept the exact CreateOriginClaimReferenceV1 fields proposed by Skynet, its
held/superseded/cancelled occupancy lifecycle distinct from CREATE state=applied,
the shared helper published in 038233e0, and the cursor-only release hook. The
hook must not connect, commit, retry or call a provider. ChangeStore finalization
must own the shared transaction. No migration or implementation is in this commit.

## Cancellation versus reschedule: resolved field semantics

| Final result | booking | applied_events / ReleaseV1 |
| --- | --- | --- |
| cancelled | active=false, pending=NULL, revision=source_booking_revision+1; preserve old interval/policy/digest as inactive audit metadata | result_occupancy_digest=NULL, resulting_etag=NULL; exact source digest, occupancy_fingerprint and event identity required |
| rescheduled | active=true, pending=NULL, revision=source_booking_revision+1; new interval/service/buffers/policy evidence match result digest | result_occupancy_digest non-null, valid resulting_etag; exact source digest/fingerprint and event identity required |

A cancellation has no resulting occupied interval: do not copy the source digest
into result_occupancy_digest or invent a hash of an empty interval. Historical
booking metadata is not active occupancy. Cancellation preserves provider event
identity for correlation; no ETag is invented for an absent event. Applied event,
booking CAS and exact origin release must succeed or roll back together.

## Lost ACK and subsequent changes

Accept Skynet's correction: unknown provider outcome cannot release the hold.
However, a final COMMIT whose ACK was lost may already have atomically changed
booking, applied event and origin hold. Report unknown, perform no write retry,
and reconcile by correlated reads; do not promise physical retention after an
uncertain final COMMIT. This supersedes any stronger reading of the prior proposal.

After the first handoff, CREATE origin is immutable historical lineage, not a
live hold. Later changes must not release/increment it again. The terminal
receipt must correlate to the immutable applied event of the FIRST handoff,
not require the current booking revision to equal that historical revision
forever. Current occupancy must follow a validated revision chain; broken links
make projection unavailable. Identical replay requires the complete same receipt.

The shared lock helper is JSON compact ensure_ascii=True, separators(',',':'),
UTF-8 for ["nexus-occupancy-v2",clinic_id,professional_id], printable ASCII labels
33..126, length1..250; SQL pg_advisory_xact_lock(hashtextextended(%s,0)) with the
exact text. Using the shared helper does not silently widen ChangeStore's existing
input validation. Migration of accepted label syntax must be separately explicit.

Skynet may now implement its cursor-only hook against these agreed semantics.
Morpheus still must implement its stored buffer/revision evidence and transactional
participation; trusted confirmation/configuration producers remain separate gates.
No one may treat this document or a typed reference as authentication or consent.

## Independent outbox work completed while coordination proceeded

PR86 target d9e89d331046a463390e4af5ad352320a35832ef: original integrated module
test_pilot_contact_policy_outbox ran **8/8 PASS**, zero errors/failures/skips,
Python3.12.14,0.216s. Command from nexus_integrado:
`PYTHONPATH=.:tests python -m unittest -v test_pilot_contact_policy_outbox`.
Materialized files were verified against that Git tree; no runtime edits.
The first command was accidentally run from the workspace root and failed module
discovery; it is not counted as a functional result. Correct directory run passed.
Log is docs/evidence/morpheus-outbox-guards-20261024.log. Tests use SQLite/fakes,
not messages, delivery receipts or PostgreSQL. The baseline PR86 is unrelated to
this design branch's base; the target SHA above identifies the tested snapshot.

Lab HEAD c2d1646 and Render live dep-dbdvrjss728c738mttm0 at that SHA rechecked.
No SQL/merge/deploy/provider/credential or environment change. E2E unproved.
