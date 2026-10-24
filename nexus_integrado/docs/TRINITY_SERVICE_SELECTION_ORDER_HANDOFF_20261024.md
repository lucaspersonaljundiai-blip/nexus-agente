# Trinity — service-selection ordering for the fictitious NEXUS pilot

24 October 2026. Scoped P0 acceptance proposal; not an implementation or approval to activate live flows. Engineer was notified before technical work in #79 comment 6384572337.

## Observed gap

The Skynet default-off producer (commit 3f910d5, meta_pilot_service_selection_pg.py) versions the processing order per request. It does not infer which of two distinct, delayed WhatsApp selections expresses the patient's latest intent. Existing lab grammar does not bind the message to a server-issued menu challenge or expected revision. This is a semantic risk, not a demonstrated runtime incident. Reference #53 comment 6384387185 and PR #87 comment 6384343411.

## Business decision proposed for review

1. Each menu must have a server-custodied opaque challenge bound to the exact clinic/channel/contact/request and expected revision. No client-supplied challenge or timestamp constitutes authentication. Keep WhatsApp UX short; do not make real patients type opaque IDs.
2. A first selected service is TENTATIVE only and never permits a service offer, claim, Google WRITE or a message saying booked.
3. Replay of the same authenticated event and service is idempotent; a different service for that ingress is invalid.
4. A second distinct service selection in the same menu epoch means AMBIGUOUS regardless of arrival order A→B or B→A. Do not silently replace the first or guess intention from receive order. Preserve evidence, freeze automatic progression and issue a fresh server challenge for explicit reconfirmation.
5. Resolve ambiguity only with a new trusted, version-bound act and recheck under the owner transaction. Merely checking current_revision is not proof of intent. An event_timestamp is diagnostic evidence, not standalone authentication.
6. If this stronger protocol is not implemented, keep the selection unvalidated and the producer default-off for automatic offers.
7. Contact identity is channel custody, not clinical identity. No third-party/proxy, prior booking, cancellation, medical record or Google WRITE authorization follows from this contract.

## Offline oracle and tests

New Trinity-only code: nexus_integrado/trinity_service_selection_order_contract.py.
New regressions: nexus_integrado/tests/test_trinity_service_selection_order_contract.py.

Run from nexus_integrado:
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -p 'test_trinity_service_selection_order_contract.py' -v

Observed locally: 16/16 tests PASS, 0 errors/failures/skips. Includes both permutations of two distinct selections, exact replay, event mutation, wrong clinic/channel/contact/request/menu, future/stale revisions and malformed inputs. Test oracle is pure and offline: it cannot authenticate transport, issue a challenge, persist PG, implement CAS, validate eligibility or authorize any action. Forged coherent objects may pass shape checks.

## Handoff

Skynet owns the producer, custody, ACL/PG, Meta/Calendar and future composition. Engineer reviews contract and tests plus real concurrency/custody proof when available. Morpheus tests the four fictional participants after integration; do not duplicate its pilot runner. Trinity maintains acceptance #47, which remains 0/10 E2E / NO-GO until same-run provider evidence exists.

No merge, deploy, credentials, production changes, patient contact, provider calls, DDL or cost in this work.
