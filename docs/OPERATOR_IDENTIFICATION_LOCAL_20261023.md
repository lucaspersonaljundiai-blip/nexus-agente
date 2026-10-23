# Supervised identity discovery — local preparation only

Local base35d053f94b0013d7b03ba88250184ad7bc060567, synthetic partial checkout.
No existing application/store was modified. New identification adapter reuses
GoogleOperatorLogin.begin for state/nonce/PKCE and GoogleLoginIdentityVerifier
for official RSA JWT verification. It never calls GoogleOperatorLogin.complete
or commit_login. Default disabled; injected provider/store have no default.

A trusted supervisor must issue a short-lived challenge (max300seconds), tied to
an independently protected browser secret. The store consumes it before begin,
then binds generated state/preauth/CSRF to that exact supervision and browser.
Callback burns the matched intent before exchange; fresh clock/deadline barriers
surround claim, provider and verification. No Calendar or refresh scopes accepted.
The preauth cookie uses a separate __Host-nexus_operator_identification namespace;
it is NOT an authenticated operator cookie. No principal/session/grant is written.

Returned VerifiedIdentityCandidate carries only verified issuer/sub, supervisor
reference and expiry for PRIVATE human review. Both authorization flags are
permanently false at construction. No method here accepts it as bootstrap approval.
A different person may identify themselves under an authorized challenge, but
identification does not authorize them. Human confirmation of the exact identity
and business binding, then independent one-use SupervisedFirstAdmin provisioning
and a fresh matching login, remain mandatory. Never auto-enroll first arrival.

The store interface has ONLY a locked in-memory TEST implementation in the test
file. Durable challenge issuance, revocation, atomic fresh-clock claim, encrypted
intent/candidate persistence and supervisor tooling remain unimplemented. No HTTP
routing, CSRF handler, trusted proxy, origin enforcement or credential loader is
added. Production host must provide those before exposing this module. Callback
path /operator/identify/callback is an isolated code contract, NOT a deployed or
Google-registered redirect. Existing Render host and variables remain unchanged.
No real challenge/credential was issued, no OAuth network request or consent took
place, no database/DDL writes, publication, deploy or paid CI occurred.

14 new tests with existing cryptographically signed RSA fixtures +349 baseline
PASS =363 offline cases, zero skips. Provider/storage are synthetic; concurrency
proves only fake-store contract, not PostgreSQL locks. Candidate output is not
backend readiness or actual identity of the user.

Focused command from nexus_integrado, existing dependency venv:
PYTHONPATH=.:tests python -m unittest test_google_operator_identification -q
Full local command: use run_operator_login_pg_lab.execute_tests with OFFLINE_MODULES
plus test_morpheus_oauth_callback_deadline, test_morpheus_published_oauth_deadline,
test_published_oauth_wsgi_boundary, test_google_operator_identification; expected363.
The committed manual CI runner stays unchanged, no CI count/proof claimed.
