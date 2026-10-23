# Operator login candidate — local evidence, not operational readiness

Remote base: PR #63, `test/skynet-google-oauth-oidc-pg-20261023`, commit `375509458ae1abe1608c347ac843ee47a71cbf04`.
The delivery adds ten implementation/test files and this document to the complete remote Git tree. All 482 pre-existing blobs are preserved. The partial local audit snapshot is not published and its synthetic commits are not upstream ancestry.

## Implemented
- Server-owned operator session resolver; strict __Host cookies, HTTPS/host and scope binding, expiry/revocation, sanitized failures.
- Disabled OAuth composition. Separate openid-only Google operator login, not Calendar consent.
- Official Google signature/claims verification, issuer/audience/nonce/at_hash, PKCE and single-use state.
- Supervised first administrator: verified subject must match a pre-authorized server record. No browser email as identity, no approval provisioning endpoint.
- HTTP browser challenge/CSRF/origin binding and PostgreSQL adapter with encrypted payloads, hashed opaque lookup keys, atomic claims, supervised bootstrap, session rotation and fresh database clock barriers.
- Exported default applications stay 503/fail-closed; nothing activates a runtime or provider exchange by default.

## Evidence
Local selection: **275 tests passed, zero skips**, including **26 PostgreSQL adapter tests against a recording stub**, not a PostgreSQL engine. Independent review was performed on the local patches. Real RSA/AES fixtures are synthetic test material, not production credentials.
Prior PR63 PostgreSQL evidence does NOT prove the new operator-login schema, transactions, concurrency, migration, or durability. No real Google login or operational Render callback was tested.

Reproduce from `nexus_integrado` using an environment with the existing pinned Google/security test dependencies:
```sh
PYTHONPATH=.:tests python -m unittest test_google_oauth_backend_http test_google_oauth_pg_storage test_google_oauth_pg_preflight test_google_oauth_readonly_preflight test_google_oauth_callback_offline test_google_oauth_official_exchange test_google_oauth_identity test_google_oauth_identity_http test_google_oauth_identity_pg_guard test_oauth_pg_lab_runner test_google_oauth_operator_session test_google_oauth_composition test_google_operator_login test_google_operator_login_http test_google_operator_login_pg -q
```
No CI dispatch is authorized by this publication. Existing manual CI runners do not automatically establish this new suite's PG coverage.

## Explicit remaining gates
1. Disposable PostgreSQL execution proving actual rollback, unique constraints, concurrent bootstrap/session claims and deadline behavior; separately authorize any install, external execution or cost.
2. Reviewed migration and least-privilege role. SCHEMA_SQL is a proposal only, never applied here. Current schema supports one initial principal per clinic; multi-operator expansion needs a reviewed migration.
3. Secure provisioning of index/encryption keys, OAuth Web client, supervised approval record and certificate refresh. No keys, credentials, approval grants or database access were created.
4. Compose a real enabled runtime only after approvals; HTTPS callback domain/URI, trusted proxy configuration, header-ambiguity rejection before WSGI, no token/query/cookie logging, UI and operational session lifecycle.
5. Browser callback context is a TTL cache, not deleted atomically with login completion; the authoritative login intent is single-use. Unknown/late COMMIT outcomes withhold cookies and require supervised reconciliation; no automatic retry or claimed compensation.
6. Calendar linking remains separate. Morpheus's Calendar deadline changes and PR64 write candidate are **not integrated**; Trinity business/booking contracts remain untouched.
7. Real Google consent, deploy, merge, production access, calendar writes and messages each remain unauthorized in this delivery.

## Publication safety
The owner authorized isolated publication and a draft PR on 2026-10-23 at 15:14 UTC, without automatic runs, merge, deploy or paid tests. Both inherited workflows are workflow_dispatch only and unchanged. PR base is PR63, not main. Render services were inspected before publication: auto-deploy and PR previews disabled; neither points to this new branch. Generic repository webhook inventory could not be read through the connector, so it is not claimed audited.

## Follow-on: prepared real PostgreSQL validation (not executed yet)
The subsequent commit adds 12 opt-in operator-login PostgreSQL cases, 7 offline opt-in guards, a dedicated runner and 8 runner guards. **290 unique offline cases passed locally**; the real cases were collected with 12 explicit skips and have NOT run.
The dedicated runner requires **282 baseline offline cases and 12 real PostgreSQL cases**, with zero skips/errors/failures and exact counts. A preliminary workflow step runs 24 guards (16 inherited + 8 dedicated; the 16 inherited are intentionally repeated in the baseline).
The registered workflow path `.github/workflows/nexus-offline.yml` is updated **only on PR66** to use `run_operator_login_pg_lab.py`; shared `run_oauth_pg_lab.py`, main, PR63 and Morpheus paths remain unchanged. Other workflow remains manual-only.
Workflow: `NEXUS — operator login PostgreSQL manual`; registered ID `391146299`; exact ref `test/skynet-google-operator-login-20261023`. It accepts workflow_dispatch only, exact branch, run_attempt == 1, a single standard ubuntu-24.04 job with timeout 15 minutes, contents read, no credentials persistence, matrix, artifacts or real-provider secrets.
A single disposable execution was authorized separately at 15:32 UTC with maximum US$0.20. At the coordinator's verified nominal Linux rate of US$0.006/minute, 15 minutes corresponds to US$0.09; this is an estimate, not a measured invoice or account-wide billing cap. **Publication does not dispatch**. The coordinator must designate exactly one executor and confirm the final SHA before that one run; no retry/re-run is authorized.
The lab exclusively creates a new owned RUNNER_TEMP/pg-local-lab Unix-socket PostgreSQL16 cluster, rejects ambient PG configuration and reused directories, uses synthetic data, and stops its server in finally. No existing database or Render resource is accessed. Approval provisioning and destructive schema reset are test fixtures inside that disposable lab only.
