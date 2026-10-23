# Independent receipt-scope regressions

Target application/fixture snapshot: `e6d1b2997ca54f38a7df2894d1833f24b487065f`.
This addition extends the journal/outbox/change-confirmation review with ten
PostgreSQL cases. The previous 46 cases are not rerun or counted as new evidence.
No application, sender, webhook, journal, Calendar or existing fixture is edited.

## Result

**10/10 real PostgreSQL tests PASS**, zero failures/errors/skips.
UTC interval: 2026-10-23T21:38:41.946785+00:00 to 2026-10-23T21:39:28.028690+00:00.
PostgreSQL 16.15, Python 3.12.14, psycopg 3.3.6. Both fixture schemas were
removed; PostgreSQL and QEMU stopped normally.

## Coverage

1. A receipt for another enrolled recipient cannot confirm the original reply.
2. An unrelated provider message identifier remains uncorrelated.
3. A correctly signed receipt routed to another clinic stays in that clinic.
4. An unknown phone route is rejected before any PostgreSQL connection.
5. A mixed-clinic batch is rejected atomically before PostgreSQL.
6. A reschedule receipt cannot confirm the later cancellation reply.
7. Reordered/duplicate read, failed, sent and delivered observations preserve
   historical delivery evidence without authorizing another send.
8. A different digest key cannot inherit the old reply binding. This is a
   negative isolation check, not a supported key-rotation procedure.
9. Failure after the receipt INSERT but before commit produces HTTP 503,
   rolls back the receipt, and permits safe receipt replay without another send.
10. Adding whitespace to the exact signed body is rejected before PostgreSQL,
    even though the resulting body is still valid JSON.

The positive controls then submit the matching receipt and require correlated
delivery where applicable. All HTTP send counts are synthetic fixture counts.

## Reproduction

Use Python 3.12 and the existing PR70/71 disposable guest/package artifacts.
The inherited fixture checks the lab marker, Unix-only PG16, non-root UID,
restricted SQL role and absence of external guest interfaces on connections.
Prepare the source from the target SHA, add this new suite, and verify the
115-file manifest (114 unchanged target blobs plus the new suite).

```sh
python tools/build_morpheus_receipt_scope_vm.py \
  --base-guest /tmp/nexus-pg/image/guest \
  --package-root /tmp/nexus-pg/root \
  --source-root /tmp/nexus-receipt-scope-source \
  --source-manifest tools/morpheus_receipt_scope_sources.json \
  --dependencies /tmp/nexus-pg/python-dependencies \
  --output /tmp/nexus-receipt-scope-result --run
```

Only `scope_suite()` is executed: ten explicitly selected `test_scope_` methods.
Inherited tests are excluded from the selection. Success requires exactly ten
tests, zero errors/failures/skips, both fixture schemas removed, PostgreSQL
stopped normally and QEMU exit zero. JSON and sanitized test log are under
`docs/evidence/morpheus-receipt-scope-20261023*`.

Python dependencies used: psycopg/psycopg-binary 3.3.6, typing-extensions 4.16.0,
cryptography 50.0.2, cffi 2.1.1 and pycparser 3.12. Package artifacts are the
previously verified PostgreSQL 16.15/QEMU/kernel artifacts; no server installation
or cloud resource change is part of this runner.

## Test-harness corrections during preparation

The first local attempt removed the fixture opt-in while clearing ambient
environment inside WSGI; seven cases failed closed as expected from that guard.
The new suite now explicitly preserves the same opt-in; the guard is unchanged.

The next attempt passed nine cases. Its commit-failure injection did not fire:
the inherited observer classified the later legacy event INSERT as a queue
operation, replacing the earlier receipt phase. The new test locally latches
the receipt phase until commit, asserts that the actual INSERT was reached,
and requires rollback plus successful replay. No original fixture is modified.
These preparation failures are not application regressions or passing evidence.

## Limits and integration handoff

The pilot schema retains the CREATE permission already required by the unchanged
sender/webhook; the journal schema remains restricted. The previously reported
DDL-in-operation limitation is not fixed or waived here. The existing sender is
still limited to the synthetic PAI role. Contact bindings, consent, Calendar and
Meta HTTP are fixtures; signature checks use a synthetic secret.

The VM has no NIC, forwarded ports or shared directories. PostgreSQL uses a
private Unix socket. RAM storage does not establish crash/power-loss durability.
This is not an RLS test, Google OAuth proof, real provider receipt, runtime
activation or E2E approval. The session-lock loss/fencing limitation of the
confirmation adapter remains open.

HEAD laboratory was rechecked as `c2d1646eef5079707abad11f86fe20a087cea07c`.
Render deploy was rechecked as live `dep-dbdqlmfb9u1s73b6t780`, application commit
`0866cc940b6fa4799b2cd61ae2a1dfcb60d003bd`. Neither was changed. Tests target the
isolated composition snapshot above, not a new deployed integration.

The review branch contains additions only. No PR is opened because the inherited
pull_request workflow would launch CI outside this execution's authorization.
No CI dispatch, merge, deploy, credentials, real message or real calendar event.
Next: owner review and coordinated integration, retaining the real-provider gate.
