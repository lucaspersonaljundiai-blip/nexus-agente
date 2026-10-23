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
