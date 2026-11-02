# Waitlist handoff — LOCAL review, OFF, no emitter or reservation

Base: PR189 product/harness `457b9c37db40e4ae0908ba6d8943591e0748ac22`,
HEAD `93001f7c67d0dfe7d7dfdaca1c58cb5e4107557b`; parent verified production
matches waitlist preparation V2 (`family_waitlist_pg` SHA256 84ce0030fc29029a2c896d6a45ebb76c6b822906bea2d27be5df2266d2b7776b).
Only the manifest files form this delta; copied working tree is NOT a full
canonical checkout for publication. Previous packages remain unmodified.

## Implemented bounded path

- A second constructor-only flag, false by default, requires the admitted
  waitlist host and the existing protected event digest key. No environment/UI
  activation, endpoint, timer thread, sender or new credentials.
- The existing consumer, under its worker fence lease, prepares at most one
  internal plan for an existing preparation. It refreshes persisted READ,
  validates current config/consent/run/occupancy and the exact approved slot.
- Session must already have the three questionnaire fields (and exam kind if
  applicable), be in `slots`, have no selected slot and no still-valid normal
  offer. The full session fingerprint is frozen, but the session is NEVER
  overwritten. Incomplete/active conversations fail closed; no new questionnaire.
- Absolute expiry is shortened, never extended: no later than preparation,
  run end or appointment start and at most 300 seconds. DB time is reread after
  locks/writes and authority validation. Each stage uses the same deadline.
- HMAC actions `NXW1` reuse the existing offer signer/reader but have a separate
  waitlist domain binding clinic, patient, run, canceled operation, slot,
  offer ID, stage and expiry. Generic ACEITO or normal `NXS1` cannot consume it.
- Existing verified inbound flow intercepts NXW1 before the generic session
  flow and calls the concrete adapter only AFTER input event INSERT. There is
  no reply or reply_payload; duplicate event follows existing inert dedup.
- Selection requires a real outgoing event for the exact reserved selection
  payload and patient, linked by `reply_refs` to a signed-status
  `reply_receipts` observation delivered/read. Accepted/sent alone, uncorrelated,
  foreign or ambiguous evidence is insufficient. The same transaction records
  the input event and its delivery provenance and creates an internal immutable
  confirmation plan. No confirmation is enqueued or sent.
- Acceptance requires another later signed input and its own delivered/read
  proof for that confirmation payload. Persisted READ must start STRICTLY after
  selection. Current availability/config/consent/run are checked again. State
  `accepted` means **interest only**, not booking, hold, guarantee or final
  reservation confirmation. Existing journals/CREATE are untouched.
- PARAR/SAIR invalidate the handoff with the existing contact→entry→preparation
  lock order, without needing READ. Terminal/replayed/UNKNOWN attempts do not
  reopen or release another candidate. Expiry is an absolute consumption gate;
  a historical row may retain its old state until invalidated, never authority.

## Deliberately absent delivery capability

The reserved payload `nexus_waitlist_handoff_v1` is not supported by the normal
sender; no code here inserts it in an outbox, attaches a provider response, or
fabricates a verified delivery receipt. Thus production consumption remains
blocked without a separately reviewed future emitter. A raw event/payload hash
is NOT a delivery assertion: concrete correlation joins are mandatory. Fixtures
create synthetic evidence explicitly; they do not establish real delivery.
Every stage needs its own payload/event/ref proof. The two receipts cannot be
substituted merely because they concern the same patient or vacancy.

## Database / permission proposal

One complementary REVIEW_ONLY migration creates a handoff ledger, provenance
FKs, bounded lifecycle/identity triggers, clinic/run RLS and immutable history.
It ends ROLLBACK; ACL comments propose explicit INSERT columns and narrow UPDATE
proof/state columns only. No existing preparation state/trigger is relaxed.
No grant, schema change or role creation was executed. Isolated PostgreSQL must
validate SQL/FKs/triggers/RLS/ACL/CAS/lock order before any activation. Missing
schema with opt-in enabled fails closed; default OFF does not query it.

## Validation and limits

Eight new tests exercise real methods using scripted SQL and READ doubles:
OFF and signed-ingest post-event routing/no outbox, distinct correlated delivery
per stage + strict post-selection READ, absent/foreign/mismatched evidence,
HMAC/stage/session/expiry rejection, consent/PARAR, unavailable mapping,
serial competing CAS/replay + lost ACK, expiry crossing a simulated write wait.
These are NOT real PostgreSQL concurrency, actual signed Meta delivery,
HTTP/OAuth, browser end-to-end or operational readiness proofs. Host/provider
runtime bindings are production code; external dependencies are doubles in tests.
A delivery receipt is historical evidence, not proof the vacancy stays free.
Reservation of a reused canceled slot remains blocked by existing uniqueness
and needs the separate occurrence/attempt identity design described in the plan.
No automatic sender, hold, provider WRITE, reservation, priority or cascade.
