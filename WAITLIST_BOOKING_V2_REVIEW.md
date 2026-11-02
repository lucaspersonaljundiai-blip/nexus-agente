# Waitlist booking v2 — local addendum

Base: exact consolidated37 patch SHA256 `d65c4c1972aacd55a71715e696c2a44b8178cb22b94ddba9d34856a33ef9d451`, HEAD ancestor `d112e309c7592de105448ec0f42806ecb28164ab`. Apply this addendum only after that consolidated patch, not independently or stacked on its earlier overlapping packages. Previous snapshots unchanged.

## Connected path

A separately default-OFF `waitlist_booking_enabled` composition option requires existing episode + waitlist/handoff + confirmation gates. Only newly planned offers receive `handoff_version=2`, purpose `booking_confirmation`, NXW2 HMAC domain and explicit “Confirmar reserva” second button. Existing v1 proposals/payloads/signatures remain interest-only; neither migration nor reinterpretation occurs.

Existing sender, first-offer custody and confirmation bridge continue to produce two exact correlated delivered/read proofs. Signed final input must carry current sender/time/tenant authority; consume checks those two distinct causal receipts, strict post-selection persisted READ, expiry, consent, active configuration/fence and shared occupancy/contact locks. No provider IO was introduced into SQL transactions.

In the same ingest cursor and transaction, v2 acceptance returns its actual event and immutable proposal provenance; staging persists the actual first selection, revalidates through the existing provider, finalizes the episode, and invokes `_claim_confirmed_booking`, now shared with normal confirmation. That routine retains existing episode admission, source booking INSERT and deadline/savepoint checks. Existing `FamilyCalendarWritePG.prepare_in_transaction` then creates the held origin/journal. Any later error rolls back handoff acceptance, input, source, selection/revalidation and journal together.

The final snapshot retains root v1 envelope for schema compatibility, embeds the immutable original v2 proposal/hash and exact handoff acceptance/selection/READ references. Owner source validation checks these against the persisted handoff. Original offer_json is never rewritten. No schema, grants, permissions or clinical-role changes.

Only `_private_staged` exits final acceptance; no acceptance prompt or success message is queued. Existing worker's CREATE APPLIED/outbox path remains the sole success path. Redelivery recovery validates exact v2 HMAC, original proposal, accepted durable linkage and both receipts; only the existing staged recovery route is eligible. Attempted/UNKNOWN are not new authority.

## Verification and limits

`OFFLINE_RESULT.json` at the package root records the final unique focused aggregate, with sockets and psycopg connections prohibited. New tests cover real ingest/consume/journal staging with SQL doubles, v1 non-promotion, held no-success output, replay, rollback, protocol/receipt/READ rejection, durable source tampering and recipient recovery. These are not PostgreSQL concurrency or E2E tests. Composed fixture seeds first delivery; second prompt/receipt follows existing sender/status primitives. Provider config/READ/revalidation and owner.prepare have documented doubles; separate tests execute source guards and admission. Target successor source/journal is produced by runtime, not seeded.

No PostgreSQL, external transport, real provider, CI, DDL or deployment executed. PostgreSQL16.15 is unavailable. Inherited PG manifests remain byte-identical and intentionally reject the changed v2 source hashes; do NOT bypass/re-hash them automatically. Existing 15 prepared base cases are not evidence of this v2 path. A reviewed v2 fixture/source manifest and genuine runtime PG test remain necessary before claiming DB concurrency/ACL/E2E validation. See root PG_V2_PREREQUISITES.md for exact reuse path.

The source validators trust the existing authenticated runtime branch boundary: ordinary confirmation requires its normal HMAC, v1 interest returns a string and never enters booking staging; there is no new ordinary-booking dependency on waitlist tables.
