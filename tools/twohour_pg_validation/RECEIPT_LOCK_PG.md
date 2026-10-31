# Receipt lock delta — 5 planned PostgreSQL cases, LOCAL ONLY

No new database/CI execution, server start, publication, Google/Render call or
production grant has occurred. Existing 27/15/8 suites are not run. The script
reuses only the 15-suite fixture/DDL helpers and preserved exact-identity guard.

## Exact cases
1. First CANCEL and REMARCAR succeed under a fake runtime role with receipts
   SELECT+INSERT, explicitly NO UPDATE/DELETE (two operation subcases, one case).
2. An already committed receipt cannot release a held v3 origin. Fixture-only
   setup deliberately skips the release hook while committing the rest of an
   otherwise real finalization, creating hostile incomplete lineage. The actual
   release hook under test must then reject that old receipt. This fixture skip
   is not production behavior or a bypass in the assertion.
3. Actual first release sees its own uncommitted receipt; a distinct privileged
   session sees zero receipts and UPDATE/DELETE affects zero rows, before the
   real hook releases the origin. No weaker receipt row-lock privilege is granted.
4. Receipt INSERT inside SAVEPOINT creates a child xid; real hook rejects it,
   complete finalization rolls back, durable earlier claim/source hold remains.
5. V3 historical replay still uses FOR SHARE: runtime without UPDATE rejects,
   privileged fixture returns unchanged result. The exact actual branch for v2
   is checked statically as FOR SHARE; **this is not a full v2 PostgreSQL replay
   proof**. Existing offline v2 regression evidence remains separate.

## Epoch boundary and source confirmation
For v3+held ONLY, product SQL requires BOTH top-level xid8 below4294967296 and
`xmin=pg_current_xact_id()::xid`. Fixture setup confirms the disposable server is
pre-wrap. The test also checks the exact guard/branches from actual source AST.
The same epoch predicate is now checked during the actual initial CLAIM before
provider effects; the final release still rechecks epoch and receipt provenance.
Post-wrap clusters and subtransaction receipts deliberately fail closed; neither
is auto-retried, migrated, unlocked or claimed as operationally supported.
No attempt is made to force billions of transactions, fake server epoch or claim
a real frozen-tuple/wrap test. PG16's explicit xid8→xid cast was confirmed in the
[official PostgreSQL16 source](https://raw.githubusercontent.com/postgres/postgres/REL_16_STABLE/src/include/catalog/pg_cast.dat), lines92–94.

## Execution contract for any future separate authorization
Use same manually dispatched exact-SHA checkout and PostgreSQL16.15 disposable
service, loopback127.0.0.1:55449/nexus_test, fake agent credentials, no secret/env
inheritance or external DSN. Python3.12 and current pinned worker requirements.
Before every reset, acknowledgement is checked before connection; exact database,
current_user/session_user/version160015 is verified on the connection before DDL.
The subsequent role/grant connection repeats that identity check. Grants apply
only to the fake fixture role in this disposable database. No receipt UPDATE
privilege is added. Existing migration wrappers remain unchanged in source.

Future command ONLY after approval:
```sh
bash tools/twohour_pg_validation/run_receipt_lock.sh
```

One job <=10minutes, contents:read, no secrets/deploy/provider network, temporary
service removed by job teardown. This harness never starts/stops a server itself.

## Local preparation evidence and limits
Python compile, bash syntax, clean worker virtualenv isolated imports and exactly
5-case discovery PASS. No-ack reset check opens zero connections. Actual signed
CANCELAR/REMARCAR input validation reaches a connection sentinel with equivalent
URI/libpq fixed targets; no DB connection follows. Source AST confirms v2/replay
remain FOR SHARE and first-v3 uses the epoch/xmin conjunction.

Google effects/config/READ/policy are inherited fixture doubles. Runtime ACLs are
synthetic local grants, not proof about Render. Full provider/supervisor/restart
or production rollout readiness remains outside scope. Future PG results unknown.
