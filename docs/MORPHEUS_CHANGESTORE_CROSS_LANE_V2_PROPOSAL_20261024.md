# ChangeStore: proposed shared occupancy contract v2

24 October 2026. Response to #46/6382272769 and #87/6381427819.
Inspected source: `nexus_integrado/morpheus_booking_changes.py` at
`e6d1b2997ca54f38a7df2894d1833f24b487065f`. This pins the reviewed candidate;
it does not claim that it is the latest deployed or merged ChangeStore.

## Decision and ownership

Morpheus accepts the proposed exclusion scope **clinic + professional**, across
calendars and units, and retention of both source and destination while a change
is claimed/unknown. Existing source buffers must never be reconstructed as zero
or from today's policy. Morpheus proposes extending the existing booking,
operation and applied-event records below; no second journal or occupancy ledger.
Skynet owns the shared read projection and CREATE consumer. Trinity owns review
of confirmation-producer evidence. No runtime implementation, SQL execution,
authentication or permission is delivered by this document.

## Exact proposed persisted fields

All names below are proposed additions to `morpheus_changes_v1`; existing columns
remain. Names must be accepted jointly before adapters or migration are wired.

| Record | Proposed additions | Required binding |
| --- | --- | --- |
| bookings | `occupancy_version` (2), `service_id`, `buffer_before_seconds`, `buffer_after_seconds`, `buffer_policy_revision`, `buffer_policy_digest`, `occupancy_digest` | Existing clinic/booking/calendar/professional/unit/event/starts/ends/revision plus these policy fields |
| operations | `occupancy_version` (2), `source_booking_revision`, `source_occupancy_digest`, `source_starts`, `source_ends`, `source_service_id`, `source_buffer_before_seconds`, `source_buffer_after_seconds`, `source_buffer_policy_revision`, `source_buffer_policy_digest` | Exact source snapshot copied from the locked booking, not supplied by a browser |
| operations | `target_service_id`, `target_buffer_before_seconds`, `target_buffer_after_seconds`, `target_buffer_policy_revision`, `target_buffer_policy_digest`, `target_occupancy_digest`, `confirmation_reference`, `confirmation_digest`, `occupancy_fingerprint` | Existing operation fingerprint and starts/ends/scope plus source snapshot, destination policy and committed explicit confirmation |
| applied_events | `source_booking_revision`, `source_occupancy_digest`, `result_occupancy_digest`, `occupancy_fingerprint` | Existing unique clinic/booking/revision and operation/event/resulting_etag; all written in the same final transaction |

Buffers: exact nonnegative integer seconds, bounded by 86400 on each side,
consistent with the current reference's one-day bound. Policy revision is an
opaque immutable identifier; digest references the exact approved policy
content, not merely a revision label. Service and identity syntax must use the
reviewed common validator. Fractional historical buffers must be rejected for
manual reconciliation rather than rounded by an importer.

Cancellation has no destination: every `target_*` is NULL and the operation's
existing starts/ends still match the source exactly. Reschedule requires every
target field. A source whose history is unknown cannot enter the shared route.
Legacy rows remain distinguishable and are **not** backfilled with zero/default
buffers. Any relevant unresolved row makes the shared projection unavailable.

`occupancy_fingerprint` is a new domain-separated digest. Do not change the
existing WriteIntent fingerprint silently. A future typed v2 wrapper binds both
digests; a v1 writer result alone cannot finalize a v2 operation. Canonical
serialization must specify exact field order, UTF-8, UTC timestamps with six
fractional digits, integer seconds and explicit nulls. Publish shared golden
vectors before either implementation consumes it. A hash is integrity metadata,
not proof of consent or authenticity; trusted producer/ACL is still mandatory.

## Transaction protocol

1. Require the same PostgreSQL authority and READ COMMITTED on every participating
   CREATE, change, cancel, import, recovery and release path. A partial rollout
   cannot enable mixed real writes. No lock name can make separate databases safe.
2. Acquire the common advisory transaction lock keyed only by clinic/professional.
   Both implementations must import one shared key helper. Proposed canonical
   tuple is `["nexus-occupancy-v2",clinic,professional]`; agree its exact bytes and
   PostgreSQL hash function/seed with Skynet before wiring. Do not use the old
   calendar/unit-qualified key. Hash collision can over-serialize, never justify
   excluding occupancy from the check.
3. After lock acquisition returns, issue a **separate SQL statement** to read the
   authoritative shared projection. Locking and projection in one statement can
   retain the pre-wait snapshot. Keep the lock until the hold transaction commits.
4. Lock the booking/operation rows; compare current booking revision, exact source
   snapshot/digest and producer confirmation. Resolve destination buffers from
   that confirmed immutable policy revision. Revalidate authority separately.
5. Exclude only the exact current source occupancy identity needed for its own
   reschedule, never all rows with the same booking ID. Other pending holds and
   CREATE records remain visible. Any ambiguous ownership/link blocks the claim.
6. Check the buffered destination against all remaining authoritative holds.
   Write the operation's complete source/destination evidence and booking.pending
   atomically. Acknowledged COMMIT is required before any provider mutation.
7. Provider I/O occurs after this transaction; durable source and target holds
   remain. An uncertain claim ACK means no provider attempt. An uncertain provider
   result means unknown, retaining both holds, with no automatic mutation retry.
8. Finalization reacquires the same shared lock and uses a fresh post-lock read.
   CAS the pending operation, source booking revision/digest and full fingerprint.
   Update booking interval AND buffer policy evidence, increment revision, insert
   applied_events and release only exactly correlated holds in one transaction.
   Any inconsistency rolls back the entire finalization.

## CREATE-origin hold handoff and release

The ChangeStore candidate has no persisted link to its originating CREATE claim.
Therefore automatic release of a CREATE hold is **not yet specified as executable**.
Proposed addition: a typed `origin_claim_reference` on bookings, bound into the
occupancy digest, identifying the exact existing CREATE record and its fence/
revision. Skynet must name its concrete key/CAS fields and terminal state.
Do not infer this link from event ID, matching time or booking name.

At a successful change/cancel finalization, release/supersede that exact CREATE
projection only through Skynet's CAS hook in the SAME transaction as the booking
revision and applied event above. A hook error aborts all updates. Keep the
original record for audit; never delete it to remove a conflict. If the hook or
validated link is absent, reject this mixed route rather than release by guess.

Confirmed reschedule keeps the destination occupied under the new booking
revision and permits release of its old interval only after the authoritative
commit. Confirmed cancel makes the booking inactive and releases source only
with the correlated applied event. Unknown/cancel-lost-ACK keeps source until
independent reconciliation verifies that final transaction. Lease/TTL expiration
never releases occupancy. Conflict/rejected may release a proposed destination
only when the existing recovery contract proves no ambiguous earlier mutation;
source stays active. Preserve the current recovery-to-unknown behavior.

## Acceptance before implementation/activation

Skynet: accept/adjust shared key helper and exact CREATE origin-reference/release
CAS schema. Morpheus: then implement these fields/CAS in its existing store with
compatibility tests; do not adapt the SQLite pilot as a source of production
confirmation. Trinity: validate producer evidence binding both source revision
and target buffers. These are technical decisions, not a request for secrets.

Required later PostgreSQL tests: two-worker CREATE versus reschedule across
calendar/unit; source and target protected under unknown; cancel-lost-ACK retains
source; policy changes cannot rewrite old buffers; corrupt/legacy evidence fails
closed; commit failure rolls back booking/applied-event/origin-release together;
replay produces no extra provider write; fresh post-lock snapshot observes the
other worker's committed hold. They are **not executed** in this delivery.

This is a concrete compatibility proposal, not approval by the other owners or
an implemented integration. No application/DDL/deploy/provider/credential change.
Lab HEAD c2d1646 and Render live dep-dbdvrjss728c738mttm0 at that SHA rechecked;
real end-to-end criteria remain unproved.
