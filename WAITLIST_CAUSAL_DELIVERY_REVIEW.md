# Separate causal-link correction — local only

Stack: frozen handoff patch `73d003eee1a350cd5f93eb85765518d0cb80750a9d15e50a25eb2998be2703f4`
+ Cut A renderer patch (hash recorded in this cut's manifest). The original
handoff package remains unchanged. Three files: one existing production module,
one existing test module and this review. No DDL/ACL changes.

## Problem and minimal correction

The confirmation is a response to the exact authenticated selection input.
That event's `recorded_at` precedes the later selection CAS `selected_at`; it is
an input timestamp, not a send timestamp. Requiring it to be after selected_at
blocked the legitimate existing response-origin model.

For acceptance ONLY, `_delivery` now requires all of:
- outgoing origin event digest equals the already persisted `selection_event`;
- same clinic/contact and exact immutable acceptance payload;
- origin timestamp in `[offer.created, selected_at]`, never fabricated;
- the existing exact event→provider_ref correlation and delivered/read receipt;
- a distinct acceptance input strictly after selected_at and before absolute
  expiry, plus fresh READ whose query start is strictly AFTER selected_at.

Selection keeps its original delivery bounds. Nothing changes the READ lower
bound, expiry, HMAC stage/domain, source identity, consent, occupancy or CAS.
The DDL already allows acceptance_delivery_event==selection_event while requiring
selection_delivery_event!=acceptance_delivery_event. No identity/receipt is
created or retimed. No outbox, queue, sender, fabricated inbound event, transport
policy, reservation or activation is introduced. In particular, production still
has no emitter; this correction alone cannot produce a delivered confirmation.
The current ingest persists the selection event with empty reply and NULL payload.
This cut does NOT fill or enqueue that event; the future emission bridge is still
absent. Matching fake evidence in tests is not that bridge.

## Focused validation

The existing eight handoff tests now use a selection source timestamp genuinely
BEFORE the selection CAS. They reject an invented confirmation-origin event even
with matching payload/receipt, retain denial for receipt of the wrong stage,
reject READ exactly at selected_at, and accept the exact causal origin with later
READ/input. Replay, loss of commit ACK, expiry rollback and withdrawal tests
remain. Scripted SQL/READ/delivery fixtures; no real PostgreSQL/concurrency or
provider. Combined with Cut A: 16 PASS, not sixteen new tests (eight new renderer
cases plus eight existing handoff cases updated for the causal contract).
