# First applied ChangeStore v2 transition

25/10/2026. Review-only, default-off and unwired. Base ced446bc3716e40228c872cdc2189eb7cf9c067e (original Skynet hook/projection preserved), plus exact reviewed Morpheus evidence mapper, tests and additive SQL from 09fddd82d6b1f8a532defc80b10866aa7639b85b. This is not a replacement for PR87 HEAD 2ef71df or later Skynet/Trinity work.

`stage_first_applied_change_in_transaction` stages the initial revision 0→1 on the caller's single cursor:

1. Require explicit enable, typed complete evidence, valid ETags, explicit calendar and original raw source snapshot. CREATE and booking digests intentionally remain distinct.
2. Require non-autocommit READ COMMITTED; acquire the existing clinic/professional advisory lock before any row lock, then separately read booking and operation.
3. Compare scope, event, expected ETag, active/pending/revision, origin reference, all source/target evidence, confirmation links and legacy fingerprint. Reject legacy, superseded, mismatched or already-applied records.
4. CAS the entire observed operation and booking rows. Persist source/target digest, revision and fingerprint in the applied event. Do not suppress event uniqueness errors.
5. Call the ORIGINAL CREATE release hook on the SAME cursor before returning a provisional result. The hook validates the original claim, updated booking, operation and applied event, then performs its own exact origin CAS.

Cancel keeps historical source interval, ETag and booking digest, makes the booking inactive, clears pending and records null resulting ETag/digest. Reschedule records all target interval/service/buffer/policy/digest fields and the returned ETag. No hash is invented.

## Boundaries and caller obligations

This is a transactional staging primitive, NOT authentication, provider proof, a claim implementation, or a durable success API. It trusts an authenticated host to obtain and bind protected evidence/confirmation and an applied provider result. A `claimed` or `unknown` operation can be finalized only after that host verifies the applied result (read-only provider reconciliation for ambiguous results). Caller-supplied DTOs/digests alone do not authorize writes. No code is connected to the existing ChangeStore or HTTP routes.

The caller must roll back the entire transaction on ANY exception, including hook rejection. The function neither creates nor commits/rolls back a connection and never returns `durable`/`may_notify`. Only acknowledged COMMIT establishes durability; a lost COMMIT ACK requires correlated read-only reconciliation. Replaying the finalizer is deliberately rejected; no second event is created. This primitive supports ONLY the first transition 0→1. Later revisions, shared occupancy-aware claim, reconciliation reader and authenticated host composition remain work for subsequent reviewed changes.

All writers must first adopt the common lock protocol and the reviewed occupancy projection. This finalizer does not by itself prevent a concurrent legacy writer or prove that the destination was available at claim time. SQL is included only as an exact reviewed dependency; no migration was executed.

## Validation

Python 3.12.14, 41 tests PASS, zero failures/errors/skips: 17 new finalization tests + 11 original hook tests + 13 original evidence tests. The original release hook executes in the new tests; it is not replaced by a stub. Network is prohibited by the fixture. New cases cover all four provisional records, cancel/reschedule, lock ordering, default-off/isolation, source and intent mismatches, unknown-to-applied reconciliation entry, CAS misses, event uniqueness/failure, origin fence/CAS rejection, whole-state caller rollback, replay and lost commit acknowledgement.

```
cd nexus_integrado
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:tests:../fixture python -m unittest test_morpheus_change_finalize_v2 test_google_create_origin_release test_morpheus_change_evidence -q
```

This uses scripted DBAPI records and a modeled caller transaction. It does NOT execute PostgreSQL SQL or prove real rollback, locking, isolation, concurrency, ACL, Meta or Google behavior. PostgreSQL transaction tests must be run before integration. Existing original import fixtures from PR64/65 are required in `../fixture`; their exact hashes are recorded in this and the preceding source-link manifest. No full upstream suite is claimed.

Fresh check: lab HEAD c2d1646eef5079707abad11f86fe20a087cea07c; live Render dep-dbeigrjncjis73ec1d1g / d7a121122a9cde6e840c9e4c8a10db27bee01b7a (finished24/10/2026 21:52:10UTC). PR122 belongs to Trinity and was left untouched. No real E2E gate promoted. No deploy/merge, persistent configuration, real calendar/message, database or credential changes.

Next: integrate a shared occupancy-aware v2 claim and prove claim/finalization/failure behavior in isolated PostgreSQL before composing with authenticated host; preserve later owner changes. Engenheiro/Skynet review requested through PR87. No new PR needed for this dependent slice.
