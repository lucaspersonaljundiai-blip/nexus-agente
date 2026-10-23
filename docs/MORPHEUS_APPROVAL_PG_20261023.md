# Private approval: independent PostgreSQL validation

Exact code/test target: `497795504ededb99b8a806c8f2c4ac0ba300681e`.
Prepared contract: `docs/APPROVAL_REAL_PG_PREPARED_20261023.md` at that SHA.
No application module, original test, host, workflow or shared branch is edited.

## Result

**9/9 real PostgreSQL tests and 22/22 offline checks PASS**, zero errors,
failures or skips. Execution interval UTC: 2026-10-23T22:26:51.833812+00:00 to
2026-10-23T22:27:52.801454+00:00. PostgreSQL16.15/Python3.12.14/psycopg3.3.6.
Both schemas and the reviewer role were removed; PG and QEMU exited normally.
JSON, exact command, environment and sanitized log are in
`docs/evidence/morpheus-approval-pg-20261023*`.

## Execution contract

The runner derives from PR71's `tools/build_identification_pg_vm.py` at
`ef8bb58e0d2daa0b2908e3988e4f1113437adbf6`, selecting the newly prepared approval
tests instead of repeating the earlier sixteen identification/intake cases.
The manifest pins 31 transitively required source/test files to Git blobs from
the target SHA. It is a selected snapshot, not a complete checkout.

First it executes 22 offline checks (17 adapter + 5 fixture guards). Then it
requires exactly nine real PostgreSQL tests with zero errors/failures/skips.
The unchanged `execute_tests` helper enforces the exact counts. The original
GitHub-hosted lifecycle is not invoked and no GitHub identity is impersonated.

The four original opt-ins are set before importing the real test modules:

```
NEXUS_PG_REAL_TESTS=local-synthetic-only
NEXUS_PG_IDENTIFICATION_TESTS=local-synthetic-identification-only
NEXUS_PG_CANDIDATE_TESTS=local-synthetic-candidate-intake-only
NEXUS_PG_APPROVAL_TESTS=local-synthetic-private-approval-only
NEXUS_PG_TEST_ROOT=/data/pg-local-lab
```

Existing guards check the marker, dedicated database, PG16, Unix-only listener,
runtime role flags and absence of ambient PG configuration. The guest verifies
non-root UID and only loopback interface. QEMU has no NIC, forwarded host ports
or shared directories. PostgreSQL uses its private guest Unix socket.

The fixture creates its own NOLOGIN reviewer role with column-limited privileges
and refuses an already-existing reviewer role. It removes the fixture-owned
role and both schemas. The wrapper independently queries the catalogs afterward
and requires zero remaining schemas/reviewer roles, a normal PG stop and VM exit.

## Nine cases

- Real foreign keys and separation of reviewer/runtime privileges.
- Four promotions with exactly one committed mapping/bootstrap.
- Promotion commit while revocation waits on an observed PostgreSQL lock.
- Pending login waits for revocation, then rejects without principal/session.
- Final-barrier failures roll back promotion and revocation mutations.
- Approval expires during an observed lock wait, rejected by the DB deadline.
- Real commit followed by simulated lost ACK persists once without retries.
- REPEATABLE READ and SERIALIZABLE reject before authority queries/mutations.
- Positive login control, then later revocation leaves the already-created
  session/account active: this is the explicit boundary of this revocation API.

## Reproduction

Prepare the same verified PR70/71 guest and PostgreSQL16.15/QEMU packages. Use
Python 3.12 and a dependency directory containing psycopg/psycopg-binary 3.3.6,
typing-extensions 4.16.0, cryptography 50.0.2, cffi 2.1.1 and pycparser 3.12.
Fetch the pinned source snapshot from GitHub and verify the manifest.

```sh
python tools/build_morpheus_approval_pg_vm.py \
  --base-guest /tmp/nexus-pg/image/guest \
  --package-root /tmp/nexus-pg/root \
  --source-root /tmp/nexus-approval-source \
  --source-manifest tools/morpheus_approval_pg_sources.json \
  --dependencies /tmp/nexus-pg/python-dependencies \
  --output /tmp/nexus-approval-result --run
```

Actual guest selection:

```python
runner.execute_tests(env, (
    'test_google_operator_candidate_approval_pg',
    'test_google_operator_approval_pg_real_guard',
), 22)
runner.execute_tests(env, ('test_google_operator_approval_pg_real',), 9)
```

## Limits and handoff

All identities, grants, sessions and reviewer privileges belong only to synthetic
fixtures in the disposable VM. No real administrator is chosen and no Google
grant, connector token, provider request, real message or real Calendar event is
involved. This does not approve the private administrative operation in a live
service or resolve private browser pairing/consent.

The VM is RAM-backed: no power-loss/crash durability is proved. Lost ACK is a
local wrapper exception after a real PG commit, not a measured network outage.
The earlier sixteen PG cases and the host's 714 offline tests remain separate
evidence; they are not added to this run's counts.

HEAD laboratory was rechecked as `c2d1646eef5079707abad11f86fe20a087cea07c` and
Render live deploy as `dep-dbdqlmfb9u1s73b6t780`, application
`0866cc940b6fa4799b2cd61ae2a1dfcb60d003bd`. Neither was changed. Host composition
`6cfcc14ab1a483258f6da10386d64ff8d0ce863a` is not the test target of this package.

Evidence is prepared on a separate review branch. No PR/CI dispatch, merge,
deploy, environment change or cost is introduced. Review and integration stay
with the code owner; real-provider E2E acceptance remains separate.

During the run, Skynet published `1018f0ba16474eb40c3dc05b656486bf694d1f78`
(parent of that change is this package's target). Its new private
`load_bootstrap` path is **not covered** by this evidence. Next validation must
pin that newer source and add real PostgreSQL coverage for reconstruction,
context binding, consumption, revocation and lock-wait expiry. This evidence
branch intentionally keeps the executed target as parent; no backport to the
shared branch or replacement of the newer loader is proposed.
