# Independent reproduction of Google CREATE composition

Target: `e48274719cfd6fd6fcf632b6eab742127482901c`, 2026-10-24.
Result: **41/41 PASS**, zero errors/failures/skips, 0.093s, Python3.12.14.
This independently executes the published suite; it adds no new test cases and
is not a security audit or real-provider integration proof.

Fetched and verified 22 original blobs: 19 selected application/test files from
the target and the three separately pinned PR64/65 dependencies. No original
source was changed. Hashes were checked before and after execution. Source pins,
exact command and full synthetic-only log accompany this report in
`docs/evidence/morpheus-create-reproduction-20261024.json`.

## Reproduce without importing other branches into the application

Materialize the selected source files into the same relative paths shown by the
evidence JSON. Place entries prefixed `fixture/` in a separate fixture directory,
preserving their remaining relative paths. They are the exact PR64/65 sources
documented in `nexus_integrado/docs/GOOGLE_CREATE_BOOKING_COMPOSITION.md`.
Use the original dependency loader/hash checks. No installation or automatic
merge of those candidate modules is implied.

```sh
cd nexus_integrado
NEXUS_CREATE_DEPENDENCY_FIXTURE=/absolute/fixture PYTHONPATH=. python -m unittest tests.test_google_create_booking tests.test_google_operator_availability tests.test_google_operator_calendar_reader -v
```

The selected snapshot contains the original namespace-package layout and
transitive local imports. No replacement package initializer was added.
The dependency fixture is required: running without it skips 25 composition
cases and must not be reported as a full passing reproduction.

## Scope observed

Published cases cover claim-before-HTTP order; buffered fresh availability;
single POST on replay; lost-response reconciliation using the same event ID;
unknown results retaining the claim; finalization failure returning unknown;
readonly/expired/revoked write authority; token rotation; malformed or changed
intent/context; configuration/policy expiry and minimum-notice boundaries.
Disabled construction performs no provider or owner action. Dependency hash
mismatch and missing dependency reject.

The tests patch sockets in CREATE composition cases, and use in-memory owner,
provider, session, policy, clock and availability fixtures. A test name mentioning
durable finalization does not make MemoryOwner durable. No SQL, real Google
event, consent, grant, patient reply or Meta delivery was exercised.

## Remaining gates and coordination

Skynet's contract correctly retains an unimplemented durable exact-confirmation
owner, separate real write policy/credential verification and controlled host
composition. PR65 booking/slot claim alone is insufficient. No owner or journal
was invented here; preserve Morpheus/Skynet ownership and coordinate that adapter.
External writers still race between availability and create; passing this suite
does not establish an atomic cross-provider transaction.

Lab HEAD rechecked c2d1646; Render live dep-dbdvrjss728c738mttm0 at the same SHA.
These are separate from the candidate tested. No runtime configuration, deployment,
workflow dispatch, new PR or cost. AT001 real-PG cedda7aa remains a separate pending
revalidation; this evidence does not replace it. Next: code owner acknowledge
reproduction and agree the exact-confirmation adapter before real integration.
