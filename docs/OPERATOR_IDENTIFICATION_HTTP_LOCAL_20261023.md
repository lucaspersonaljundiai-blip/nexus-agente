# Supervised identification HTTP — isolated local preparation

Base: fa63490c772064cb072b5f84a89af32bdddecb6a, synthetic partial tree.
Only new HTTP adapter, focused tests and this document. Existing host, core,
PG adapters, deployed routes and manual CI runner are unchanged.

The adapter adds GET /operator/identify (browser CSRF challenge only), same-origin
POST /operator/identify/start, and GET /operator/identify/callback. These are local
contracts, NOT registered Google redirect URIs or deployed routes. Default 503.
It reuses cookie parsing, browser-store records, official-verifier identification
core/state/nonce/PKCE and buffered WSGI response handling. It does not reuse login
completion, issue an operator session, grant roles or accept an email as subject.

## Trusted inputs, not public onboarding

A supervisor must provision the short-lived challenge and independent browser
binding BEFORE this app is used. Inject the supervisor challenge on the server,
never from URL, body or headers. Establish __Host-nexus_identification_browser
via a reviewed trusted flow with Secure; HttpOnly; Path=/; SameSite=Lax, no Domain.
This adapter deliberately does not issue that cookie or supervisor challenges.
A single ceremony app receives its challenge; no multi-tenant global ceremony
registry or public supervisor enrollment API is introduced.

Browser CSRF and callback records reuse the existing encrypted browser_store,
with separate cookie names and domain-separated digests including the browser
secret. A foreign browser cannot consume rightful browser records. The core/PG
store also binds challenge/browser/state/preauth/CSRF and enforces one use.
Trusted WSGI scheme/Host are required; forwarded headers are not trusted here.
The outer proxy/server must reject ambiguous raw headers and exclude query,
cookies, codes, CSRF, tokens and private identities from access/exception logs.

Candidate intake is an explicitly injected PRIVATE callable, not a production
implementation or an approval mechanism. It must persist only bounded, encrypted
review material with current TTL and return literal True after definite success.
Callback returns only awaiting_private_supervisor_review and false auth/admin/
connected/readiness flags. No subject, issuer, credentials or challenge is sent
in that JSON. Unknown intake outcomes are denied without retry; the OAuth state
is already consumed. Late acknowledgments may mean a private record was stored:
403 is not a rollback guarantee, and intake must enforce expiry independently.
No candidate is an authorization. A supervisor must revalidate current authority,
inspect exact verified identity and intended binding, then explicitly provision
one-use approval; a fresh matching login remains required.

## Remaining operational gates

- Run the nine prepared real PostgreSQL identification tests in the trusted PR70
  disposable Unix-socket lab. Offline fixtures do not prove ACL/locks/durability.
- Implement/review actual supervisor challenge provisioning and browser delivery;
  no first-arrival owner or public issuance is allowed.
- Implement private durable candidate intake/review and separately authorized
  approval provisioning. No fake sink is a production fallback.
- Compose these dependencies and routes only after review, with bounded ceremony
  selection, private data handling, trusted HTTPS/proxy and correct registered
  callback. Existing Render host is deliberately unchanged.
- Real credentials, grants, migration, deploy and Google consent remain separately
  controlled. This commit performs none and makes no Render/Google E2E claim.

Focused command from nexus_integrado (existing venv):
PYTHONPATH=.:tests python -m unittest test_google_operator_identification_http -q
20 tests use signed RSA fixtures, explicit fake browser/identification stores and
private sink. Cover origin/CSRF/browser binding, replay, expiry/clock regression,
unknown intake outcome, output failure, default closure and no authorization.
