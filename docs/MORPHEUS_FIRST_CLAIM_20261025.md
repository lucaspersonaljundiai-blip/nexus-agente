# First ChangeStore v2 claim: conservative shared occupancy

25/10/2026. Review-only child of 2bdda6b307bdeaeb39ed4baecadbbd0867f3fd72. Default-off, unwired, no changes to existing Skynet/Trinity sources.

`stage_first_change_claim_in_transaction` validates complete source/target evidence and the canonical CREATE origin link. It calls the ORIGINAL shared occupancy projection, which requires non-autocommit READ COMMITTED, obtains the clinic/professional advisory lock before row locks, and performs separate bounded reads of CREATE, bookings, operations and events. Missing, corrupt, orphan or excessive evidence rejects the claim.

Reschedule compares buffered half-open target occupancy against EVERY projected hold. There is deliberately NO same-booking exclusion. Even overlap with the original source is refused; adjacent protected intervals are accepted. This conservative restriction avoids releasing or ignoring uncertain holds by booking ID. Cancel has no target-overlap test, but still requires the complete valid projection.

Under the retained lock, it reads and locks the booking; compares scope, event, ETag, active status, pending=NULL, revision0, origin reference, all source fields and booking digest; requires linked original CREATE and booking holds; inserts the complete v2 operation and CASes the exact observed booking to pending. A duplicate operation is an error, never silently reused. All values are parameterized. The schema remains the reviewed existing three-table extension.

The result is PROVISIONAL, not durable and not permission to call Google. A trusted authenticated host must validate current confirmation, availability and policy, supply protected evidence, COMMIT and observe its acknowledgement BEFORE any provider mutation. On any exception it must roll back the entire transaction. A lost claim COMMIT acknowledgement needs read-only reconciliation, not a repeated provider request. All writers must participate in the shared lock protocol. This isolated primitive cannot make mixed legacy writers safe.

Only the initial revision0 claim is supported. The previous initial finalizer can consume its persisted operation and stage the applied event + original CREATE release. Later revision claims/finalizations, own-source-overlap exception, authenticated host and read-only reconciliation are still pending. No provider call, connection creation, transaction management, notification or automatic retry is included.

## Evidence

67 tests PASS, zero errors/failures/skips on Python3.12.14: 13 new claim tests, 17 finalizer tests, 13 original projection tests, 11 original hook tests, 13 evidence tests. New cases include full claim→finalizer for reschedule/cancel, source overlap refusal, exact buffer boundary versus one microsecond overlap, another CREATE hold blocking the destination, corrupt/overflow projection, disabled/wrong isolation/later revision, stale ETag, insertion/CAS failure with modeled caller rollback, replay and lock order.

```
cd nexus_integrado
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:tests:../fixture python -m unittest test_morpheus_change_claim_v2 test_morpheus_change_finalize_v2 test_google_shared_occupancy_projection test_google_create_origin_release test_morpheus_change_evidence -q
```

The original projection and hook execute; DBAPI and caller rollback are simulated. This does NOT validate PostgreSQL SQL syntax, isolation, real locks, concurrent transactions, provider authorization, Meta, Google or E2E delivery. Existing external import fixtures and their hashes remain those in MORPHEUS_FIRST_FINALIZATION_MANIFEST_20261025.json; no whole upstream suite is claimed.

Fresh inspection: lab c2d1646eef5079707abad11f86fe20a087cea07c; live Render dep-dbeigrjncjis73ec1d1g / d7a121122a9cde6e840c9e4c8a10db27bee01b7a. Latest PR87 discussion had no new review of our preceding delivery. Trinity PR122 work was preserved. No operational gate promoted; no deploy, merge, DDL, secrets, real calendar or message changes.

Next: real isolated PostgreSQL claim/finalizer failure and concurrency validation, then reconciliation/host integration under owner coordination. Engenheiro notified before implementation and asked to review the result in existing PR87; no duplicate PR.
