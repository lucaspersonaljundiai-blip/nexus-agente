# Default-OFF response to a real waitlist selection — LOCAL review

Stack: PR189 HEAD `93001f7c67d0dfe7d7dfdaca1c58cb5e4107557b` + handoff
`73d003ee…2703f4` + renderer `afccdee9…dd3cf6` + causal fix `ca31ac2e…9f7ed`.
The earlier packages remain unchanged. Only this manifest's files form the delta.

## Complete bounded local path

1. Existing WSGI signature/clinic/test-phone gate authenticates the raw inbound
   message. `_parse` preserves its optional Meta `timestamp` but does NOT itself
   verify signatures. Legacy messages without that field remain compatible.
2. The new constructor-only flag defaults OFF and requires the exact handoff,
   runtime fence and run. The bridge requires a current real thread admission
   operation, unchanged generation, RUNNING/heartbeat/current run and host state.
3. For NXW selection, a SQL preview verifies current patient/session/preparation,
   planned state and exact selection HMAC. It derives the fixed confirmation
   payload; acceptance inputs never queue a response. Source timestamp must be
   a canonical 10-digit Meta epoch string, not future and strictly less than
   300 seconds old according to DB time. It is bound to the same parsed sender,
   provider message ID/event digest, clinic and protected digest key.
4. Existing ingest INSERTs the AUTHENTIC selection event with that queued reply.
   Real handoff consume then verifies correlated delivery of the original offer,
   current READ/availability/consent/run and selection CAS. An immutable dispatch
   record is INSERTed in the SAME transaction. Any failure rolls back previewed
   queued reply, input event, selection and dispatch together. There is NO
   UPDATE(reply_payload) or fabricated inbound/source event.
5. Raw destination comes transiently from that signed inbound message. The
   dispatch stores only existing contact digest, exact selection event/operation,
   source time, payload fingerprint, fence generation and absolute deadline.
   It stores no raw phone, provider message ID, token or raw webhook.
6. The existing synchronous sender is still the only HTTP transport. It accepts
   the reserved plan only with this concrete same-host bridge. Before claiming,
   SQL checks current handoff, exact dispatch/event/payload, consent/config/READ,
   availability/run and current lease. Claim commits before HTTP. Immediately
   BEFORE HTTP, after any existing optional callback, the bridge rechecks them
   in a new transaction and compares the exact permit. There is no boolean
   bypass. Normal sender behavior remains unchanged without the bridge.
7. Existing accepted-response correlation and signed delivered/read status
   ingestion remain mandatory. Accepted/sent alone cannot authorize interest
   acceptance. The subsequent acceptance consumes the exact selection-origin
   confirmation and requires its own later signed input and strict post-selection
   READ. It records INTEREST only, not hold/reservation/Calendar WRITE.

## Finite, nonrenewable limits

Response deadline is min(original handoff expiry, signed source timestamp+300s);
original handoff already bounds preparation/run/slot start. DB clock is rechecked
before/after staging, before claim and immediately before HTTP. Redelivery cannot
renew a timestamp or recreate dispatch; duplicate input is inert. Failed schema,
privilege, consent, source timestamp, receipt, READ, lease or deadline denies.
A post-claim denial/timeout follows the existing UNKNOWN/no-retry behavior. Lost
commit ACK requires reconciliation, not another send or another recipient.
No finite precheck can eliminate external-call TOCTOU or network ambiguity.

## Migration / permission proposal only

A new append-only `nexus_family_waitlist_confirmation_dispatch` table references
exact handoff selection and patient event, with clinic/run RLS, immutable/delete/
truncate guards and a <=300-second source-time deadline. SQL ends ROLLBACK.
Proposed ACL: SELECT plus nine explicit INSERT columns only. No UPDATE/DELETE,
new event-payload grant, new receipt privilege, role or credential. Immutable
rows are read without FOR SHARE, avoiding an unnecessary UPDATE privilege.
Schema/ACL/effective preimages and real concurrent PostgreSQL behavior still
need separate isolated validation and activation approval. None was applied.

## What the tests demonstrate

Eight new offline cases execute the REAL ingest, handoff consume, bridge,
existing sender (no renderer monkeypatch), signature/route inspection, status
parser/receipt insertion and acceptance. Main case follows actual selection
INSERT→queued payload→one fake HTTP→signed status ingest→real acceptance consume.
A first-offer delivery is explicitly seeded as fixture evidence: this increment
CANNOT send the first/proactive offer. Database/READ and fence metadata are
scripted doubles; the concrete fence thread operation is fixture-owned. Real
sockets/libpq are blocked. This is not full WSGI endpoint/browser or PG testing.

Other cases cover OFF, missing/old/future/malformed source timestamps, duplicate
source deadline preservation, proof/dispatch failure rolling back the queued
input, lease/generation/consent/expiry failures, revocation after claim, a slow
optional callback crossing expiry before HTTP, timeout/lost ACK/no replay, causal
origin and strict post-selection READ. No real provider request occurred.

Final narrow suite: 52 PASS (8 new +44 existing). A broader local run produced
67 PASS /7 FAIL out of74. The same seven host-fixture failures reproduced BEFORE
this bridge, in frozen causal tree (15 PASS /7 FAIL out of22): legacy fixture
uses clinic `clinic`, while canonical HEAD93001 reply privilege guard requires
`nexus-piloto`. They were neither suppressed nor edited; details accompany the
review package. Do not report the wider suite as green.

## Still absent / not authorized by this code

No proactive first-offer sender, asynchronous destination custody, pull UX,
background dispatch retry, template enrollment, clinical priority, next-recipient
cascade, hold or booking. The 300-second authenticated-source check is a
conservative local response bound, NOT a certification of every Meta 24-hour
policy requirement. Live sender policy/activation remain separately gated.
No PG/CI/publication/deployment/grants/credentials/provider actions were performed.
