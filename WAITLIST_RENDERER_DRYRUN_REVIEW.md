# Cut A — strict renderer, local no-network integration only

Stack: PR189 HEAD `93001f7c67d0dfe7d7dfdaca1c58cb5e4107557b` /
code `457b9c37db40e4ae0908ba6d8943591e0748ac22` + frozen handoff patch
`73d003eee1a350cd5f93eb85765518d0cb80750a9d15e50a25eb2998be2703f4`.

Only three files form this cut: one new pure renderer, eight-test module, this
review. Production sender, receipt primitives and generic buttons are UNCHANGED.
Their exact canonical HEAD93001 bytes were materialized for tests (not a patch):
- sender Git blob `324516e6872cb8fc51459531ba57db90915886e0`;
- receipts Git blob `98b5c452a3fe1a206198a8d3793419b552410938`;
- buttons Git blob `59d668ac2d9b8f7886a7d989a2ecb2094df388a3`.

## Renderer contract

`render_waitlist_plan` validates the exact reserved selection/acceptance plan,
protected offer/HMAC domain, contact HMAC for the supplied destination, fixed
visible text/title, distinct stage, absolute expiry and single-slot shape.
It produces one Meta interactive button wire object, stripping internal plan
metadata rather than leaking it into text. No fallback, network, DB, flags,
scheduler, endpoint, sender authority or new credential access. It is NOT
called by any production route. The ordinary sender STILL rejects the reserved
payload and NXW1. Rendering alone asserts neither consent nor conversation policy.

## Eight local tests — what is real and what is fake

The tests load the canonical existing sender, schema/23-privilege guard,
claim-before-HTTP code, accepted-response correlation, webhook signature/route
inspection, status parser and receipt primitives. The transport renderer is
replaced by a clearly marked TEST ONLY seam; SQL connections/effective privileges,
transaction faults and HTTP responses are synthetic. Socket access is blocked.
Synthetic inbound/outgoing event fixtures do NOT constitute a production emitter.

Covered: default production rejection before claim; strict distinct renderings
and tamper/destination refusal; claim committed before one fake HTTP, accepted
alone denied as delivery, signed delivered correlation; wrong recipient/payload/
signature denied; timeout→UNKNOWN without retry; lost claim/result ACK without
second fake HTTP; expiry/consent/privilege/pre-effect fence failures; second
reserved plan rendering plus sent versus read receipt semantics. The real
handoff `_delivery` proof query is exercised with a SQL double. Full handoff
consumption remains covered separately by the existing handoff tests, not a
single real end-to-end sender/ingest/database run.

Eight tests PASS. Actual external attempts: ZERO (network blocked). Existing
sender return field `external_attempts=1` in a simulation is an internal code
result, NOT an actual provider request. No PG, SCRAM/TLS connection, Meta/Google,
CI, publication or live state was exercised. Replayed/UNKNOWN outcomes never
unlock a second recipient or reserve anything.

## Missing, not mocked as ready

No asynchronous destination custody, durable dispatch origin, provider timestamp
retention or 24-hour conversation-policy validator is implemented. The tests do
NOT claim old/missing/future timestamp policy checks. No UX switch to patient
retrieval/pull is made. No production sender gate is added or enabled. Future
emitter/conversation-policy work needs its own design/approval; sender activation
and real messages are outside this cut. No reservation, hold or Calendar WRITE.
