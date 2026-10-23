# OAuth and response receipts in the Render test runtime

The webhook previously returned 404 for Google OAuth and discarded the outgoing
provider message identifier. This release adds the Google host to the existing
WSGI entry point and binds each accepted family-pilot response to signed Meta
statuses in the same PostgreSQL transaction as its accepted state.

The deployed branch remains `feature/nexus-meta-webhook-http-probe-20261021`.
Base: `d74c1ca5799f0d788c6a2b5f5ff10f282f723c85`. Google modules are reused from
PR #66 at `23a8f27d067aa0a471f584a4e7c1197f41afaba5`; the receipt ledger is reused
from PR #41 at `fbe9a49ff29c1f709c9ee306d1518209ff831e0e`. Unrelated branches,
workflows, production data and Google Calendar writes are unchanged.

## Response evidence

- Persist only a purpose-bound HMAC of the provider ID, scoped to clinic,
  Meta test phone and contact digest. Retain the configured digest key.
- A receipt arriving before the send response is retained and later reconciled.
- Identical receipts are idempotent; failed does not erase delivered/read.
- No acknowledgment before commit; a failed send-result commit remains
  attempted/unknown and never permits automatic resend.
- The report separately counts accepted responses, correlated delivery
  evidence and correlated failures.
- Historical responses whose raw provider ID was discarded cannot be
  reconstructed or claimed delivered. New replies retain the association.

## Google host

Published routes: GET `/oauth/google/status`, POST `/oauth/google/start`,
GET `/oauth/google/callback`, GET `/operator/login`, POST `/operator/login/start`,
GET `/operator/login/callback`.

The host uses the existing encrypted PostgreSQL stores, server-side operator
sessions, verified Google subjects, CSRF/state/PKCE, exact redirects and bounded
provider HTTP. Certificate bundles refresh from Google's fixed HTTPS endpoint.
No schema, operator principal or Google grant is created by importing this host.
Missing configuration returns 503 with `google_connected=false`, never 404 or a
false success. A stored read-only grant still does not prove Calendar access.

Required private settings: `NEXUS_GOOGLE_CLIENT_ID`, `NEXUS_GOOGLE_CLIENT_SECRET`,
`NEXUS_GOOGLE_ORIGIN`, `NEXUS_GOOGLE_BINDINGS_JSON` (rows containing operator,
clinic, explicit test calendar and verified Google subject), independent stable
32-byte base64 `NEXUS_GOOGLE_ENCRYPTION_KEY_B64` and `NEXUS_GOOGLE_INDEX_KEY_B64`,
and the existing `NEXUS_META_POSTGRES_DSN`. Activation additionally requires
`NEXUS_GOOGLE_OAUTH_ENABLED=1`, the two supplied SQL schemas and a supervised
operator principal provisioned through the existing login enrollment contract.
The exact two callback URLs must be registered for a Google Web OAuth client.
Server/proxy access logs must omit queries, cookies, headers and bodies.

## Validation

322 targeted tests passed locally: OAuth/identity/session/storage, webhook,
receipt ledger/crash recovery and 16 new runtime integration cases.
The new cases execute sender + signed webhook + ledger SQL with SQLite dialect
adaptation and fake provider HTTP. This alone is NOT PostgreSQL/Google/Meta proof.

`NEXUS_PUBLISHED_INTEGRATION_PG_SMOKE=1` runs the real sender + signed receipt
processing against PostgreSQL in session-local TEMP tables, with fake HTTP.
It pins the existing test database name, checks temporary catalog identities,
verifies receipt-before-response, duplicate handling and rollback, and closes
the connection to remove every fixture. No external sends or permanent rows.
The fixed private log `NEXUS_PUBLISHED_PG` records the actual result.
Real Google consent and real end-to-end WhatsApp delivery remain separate checks.
