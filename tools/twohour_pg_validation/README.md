# Disposable PostgreSQL acceptance harness (27 cases)

**Destructive, fictitious fixtures only.** This harness drops/recreates `public` and
`nexus_pilot_refresh_v1` in `nexus_test` and creates the fake `fixture_runtime` role.
Never point it at production. No arbitrary DSN or DATABASE_URL is accepted.

## Authorized workflow contract
- Manual `workflow_dispatch` only. No push, pull_request, schedule, or deployment.
- GitHub Actions run requires separately confirmed included quota and user authorization.
- `permissions: contents: read`; no secrets; no environments; no deployment commands.
- One job, `timeout-minutes: 10`, standard included-quota Linux runner.
- App checkout pinned to exact reviewed commit SHA, `persist-credentials: false`.
- PostgreSQL service `postgres:16.15`, temporary container, port mapping
  `127.0.0.1:55449:5432`, no host volume or external database.
- Service environment: `POSTGRES_USER=agent`, `POSTGRES_DB=nexus_test`,
  `POSTGRES_PASSWORD=fixture-local-only` (public fake fixture credential, not a secret).
- Health command `pg_isready -U agent -d nexus_test`.
- Python 3.12; install `python -m pip install -r tools/twohour_pg_validation/requirements.txt`.
- Run `bash tools/twohour_pg_validation/run.sh` from the pinned checkout.
- Always dispose service/runner at job termination. No live participant data exists.

The harness rejects identities other than `nexus_test/agent/agent` and PostgreSQL
version number `160015` before fixture DDL. It connects only to fixed loopback
127.0.0.1 port 55449. It does not compile PostgreSQL, call Google/Meta/Render, or
provision any real privileges. Runtime ACL tests grant only disposable fixture roles.
Review-only migration files are transformed ROLLBACK→COMMIT in memory solely for
this explicit isolated test. Repository SQL files remain review-only and unchanged.

## Scope
The exact 27 tests preserve the original local harness coverage: rollback-default
DDL; archival/immutable UPDATE, DELETE, TRUNCATE; 300/7200-second durations;
concurrent CAS, stale/repeated starts; SHARE lock, transaction rollback; durable
operation leases, drain/refresh/resume and readiness; stale generation; UNKNOWN;
2-second lock timeout; lost commit ACK injected after actual commits; private
verification rollback; principal/isolation checks; limited column ACL and private
approval isolation; duration/FK/lock-anchor constraints.

Approval callbacks and network-ACK failures are fakes. Passing this suite would
prove those SQL/transaction fixture behaviors only, not Google E2E, production
ACL/RLS, provider refresh, or live deployment readiness.

## Current evidence
Prepared and syntax checked only. The earlier local PostgreSQL 17.6 server attempt
was blocked by sandbox socket restrictions; **0 database tests have run locally**.
This Actions adaptation has not been executed or dispatched by its author.
