# Independent review: exact-byte manifest binding

Target: `71d5a43f0ce0ea75f662914adb5b0ecf3d7128b9`, PR75.
Executed 2026-10-23 (America/Sao_Paulo), Python 3.12.14.

**93/93 PASS**, zero errors/failures/skips, 1.343 seconds: 52 existing PR62
tests, 24 existing PR75 tests, 12 previous independent CLI regressions and five
new V2 integration cases. These counts describe this run, not additional E2E
coverage to add to prior runs. Four original source/test blobs were fetched
from GitHub and verified before and after execution.

The independent test file extends the review at `03b192d`; the original
application and tests are unchanged. Its 17 cases launch real CLI subprocesses
with the actual PR62 sibling module, without import stubs or patching. Existing
PR75 tests retain their own explicit stubs, separately from these integrations.

## Five new cases

1. A replacement manifest with the same record count and valid upstream schema
   is rejected using the original digest. Rebinding the new bytes yields NO_GO.
2. Whitespace, formatting and equivalent JSON Unicode escaping change the bytes:
   stale digest rejects; digest of the exact new serialization accepts metadata.
3. Matching digest does not bypass real upstream URL validation or duplicate-key
   rejection. Error output remains the generic fixed message.
4. Changing V2 to V1 while retaining the digest rejects. Removing it explicitly
   restores legacy mode, with `manifest_digest_binding_verified=false` and NO_GO.
5. Exactly 1,000,000 bytes of valid padded JSON accepts; 1,000,001 bytes rejects
   even with a matching digest.

No blocking defect found within this reviewed scope. Source inspection confirms
the parser and digest use the same bounded byte read. This is not a claim of
runtime filesystem race testing. Digest consistency is not authenticity; an actor
can replace both files or explicitly choose legacy V1. Reviewers needing exact-byte
binding must require V2 and verify its binding flag, while still independently
checking the real evidence. Neither version authorizes provider operations.

## Reproduction and evidence

```sh
cd nexus_integrado
PYTHONPATH=.:tests python -m unittest test_trinity_acceptance test_trinity_witness_correlation test_morpheus_witness_cli_integration -v
```

Provenance JSON and complete synthetic-only log:
`docs/evidence/morpheus-pr75-v2-20261023*`.

HEAD laboratory was rechecked as `c2d1646eef5079707abad11f86fe20a087cea07c`.
Render live is now `dep-dbdvd859fdbs738q7vi0`, also at `c2d1646`, superseding
the previous deployment. This review did not change Render. The separate
interactive operator's preparation is recorded in issue46/6377289335 and is not
repeated or represented as an operation by this review.

No PostgreSQL/provider execution, credential access, configuration mutation,
workflow dispatch, merge, deploy or E2E acceptance. Trinity retains PR75;
Skynet retains runtime/DDL changes; the interactive Render session retains
the compute preparation. Next: incorporate this review and require V2 for the
future witness package; real journey evidence remains a separate acceptance gate.
