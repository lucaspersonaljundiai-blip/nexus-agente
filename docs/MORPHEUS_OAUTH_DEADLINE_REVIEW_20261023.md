# OAuth callback deadline — independent review, 23 October 2026

Review base: PR #63, commit `375509458ae1abe1608c347ac843ee47a71cbf04`.
This proposal is on a separate review branch. It does not modify Skynet's branch,
enable the backend, change scopes, create another PR, deploy or dispatch CI.

## Defect and correction

The readonly callback checked operator/intent expiry at request start only.
A slow code exchange or account verifier could cross the deadline and still
invoke the vault and return HTTP 200. OIDC already checked the deadline before
signature verification, but did not recheck before storage after verification.

Both profiles now refresh the server clock after exchange and immediately before
starting storage. The minimum of original intent, original session and current
session deadlines applies. An expired authorization returns the existing
sanitized 403, releases the enrollment lock, leaves the consumed callback
non-replayable and never calls the vault. Unknown storage outcomes retain their
existing reconciliation semantics.

This does not guarantee that storage itself commits before the deadline or
implement live session revocation. The check bounds admission to storage.

## Reproduction and validation

Ten new offline tests use synthetic identities/tokens, controlled clocks and
blocked sockets. Eight cover readonly exchange/verifier delays, exact deadlines,
no vault call, lock release, replay and still-valid callbacks. Two use the
official Google RSA verifier with synthetic keys to cover verification finishing
at/before the session deadline.

- Original source: seven failures out of ten; expired callbacks returned 200.
- Corrected source: **149 tests passed, zero skips**: 134 existing OAuth/identity,
  five existing OIDC-PG guards and ten new deadline regressions.
- Baseline existing selection separately passed 139 tests.
- An initial 155-test selection also attempted the runner guards: four errors,
  three due to this executor's root UID and one due to an undownloaded workflow.
  Those 16 runner tests were excluded from the 149 count, not claimed as passed.
- Python 3.12; official google-auth 2.62.0; cryptography 50.0.2.
- No real PostgreSQL, Google login/API, Calendar, WhatsApp or Render write.

Reproduce from `nexus_integrado` with an isolated environment containing
`requirements-google-oauth-identity-test.txt`:

```sh
PYTHONPATH=tests:. python -m unittest \
  test_google_oauth_callback_offline test_google_oauth_official_exchange \
  test_google_oauth_readonly_preflight test_google_oauth_backend_http \
  test_google_oauth_pg_preflight test_google_oauth_pg_storage \
  test_google_oauth_identity test_google_oauth_identity_http \
  test_google_oauth_identity_pg_guard test_morpheus_oauth_callback_deadline -q
```

The manual PG runner's explicit module list does not include this new regression
module. Its owner should include it and adjust the expected test count when
integrating this proposal; this review leaves the reserved runner unchanged.

## Integration boundary

Next: Skynet reviews/absorbs the proposal into #63, then runs the final PostgreSQL
composition only after the separately required quota/execution authorization.
No evidence here proves the full Meta delivery chain or server OAuth against
Google. Lab HEAD was rechecked as `d74c1ca5799f0d788c6a2b5f5ff10f282f723c85`;
Render live deploy `dep-dbdka3on74is7393g2ag` uses that commit, not this proposal.
