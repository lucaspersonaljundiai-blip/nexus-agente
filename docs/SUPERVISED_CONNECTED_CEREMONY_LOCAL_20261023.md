# Connected supervised first login — local candidate only

Full host base: local85f36951420d10a9de54b553fd5665861bf0a095, corresponding
published6cfcc14ab1a483258f6da10386d64ff8d0ce863a. Preserve its complete tree.
Private adapter is copied EXACTLY from5bbe10413b490eed51c0a416401860cabf94a262:
blob6993cdb2145089235034e39980a975d03ce1ad0b. No replacement of host with the
older approval branch runtime. No deployment, credentials, real authority or
PostgreSQL execution performed during this work.

## One finite connected ceremony
1. Operator enables the separately reviewed deployment/configuration only after
   authorization. Default NEXUS_GOOGLE_ENROLLMENT_ENABLED is absent/off. Calendar
   NEXUS_GOOGLE_OAUTH_ENABLED and bindings are separate and remain unchanged.
2. Android opens /operator/enroll on the configured HTTPS origin. The page sets
   a random __Host-nexus_identification_browser cookie, Secure/HttpOnly/Lax, and
   shows only its domain-separated digest as a public pairing identifier. This
   neither authorizes a supervisor nor creates any database record. The existing
   HMAC index key derives server-only challenge/approval references; no new
   persistent secret, password or public administrative API is introduced.
3. An authenticated operator in a supported PRIVATE terminal runs:
   `python -m nexus_adaptacao.google_operator_ceremony_admin authorize`
   Explicit confirmation and pairing ID are required. The administrative DSN is
   transient getpass input, never command-line/environment/runtime configuration.
   Existing key variables are read privately; no value is printed. This inserts
   a supervisor/challenge with a five-minute deadline, no overwrite/upsert/retry.
4. Android clicks Identify. The UI calls the existing same-origin CSRF endpoints;
   a small bridge returns the already-validated Google authorization redirect to
   JavaScript. Google callback stores only the verified candidate, then renders
   an authoritative awaiting-private-approval result with a link back to /operator/enroll. Candidate is NOT administrator or authenticated operator.
5. Private terminal `... review` displays the verified subject/context privately.
   `... approve` requires exact verified subject plus operator/clinic/calendar and
   explicit authority confirmation, then calls existing transactional promote.
   The chosen account/agenda guide this action, not an inferred email-as-sub.
6. Android clicks Complete approved login. The public runtime reconstructs the
   bootstrap by server-derived reference using only existing bootstrap SELECT
   privileges. It NEVER imports the private adapter or administrative DSN.
   Existing login performs a second verified Google login and atomically checks
   and consumes the bootstrap. Callback sets session cookie and renders an authoritative session-created result.
   Subsequent Calendar consent uses the existing separate flow; this page does
   not consent to Google Calendar or write events.

Pairing ID is not bearer authority; raw cookie is never displayed. Refreshing
page does not extend server challenge/approval TTL. Expiry/replay requires a new
browser pairing, not reactivation/upsert. Existing public endpoints remain
unchanged when enrollment is off. No first-visitor administrator. Google OAuth
protocol state/code still traverse their normal redirect URL; existing log
redaction/privacy gates remain mandatory. Do not claim no OAuth code in URLs.

## Required operational gates (not automatically executed)
- Confirm a supported private execution channel; current Free service cannot
  supply SSH/Shell. Paid plan/user activation remains separate from this code.
- Audit unrelated host startup hooks BEFORE any redeploy/upgrade; this patch
  intentionally does not run/disable shared Meta/family startup behavior.
- Apply reviewed schemas/least-privilege ACLs only through authorized admin work.
  Private authorize additionally needs INSERT supervisors/challenges; private
  review/promotion uses previously documented administrative privileges. Runtime
  gets NO new administrative privileges. No schema/role SQL is run by this CLI.
- Provide existing restricted runtime DSN and existing stable AEAD/index keys;
  private DSN custody stays outside public process/env. CLI refuses non-TTY.
- Register exact /operator/identify/callback and /operator/login/callback in the
  backend's OAuth client, verified HTTPS/proxy origin. No config changed here.
- Explicitly approve real identity and admin/Calendar-link authority in the
  private ceremony; chat account choice is not itself a Google subject proof.
- Independent code review, later real-PG coverage for new provisioning/read SQL,
  and real browser/Google/Render smoke. Existing nine/eleven PG claims do not
  automatically cover this new command/composition.

## Evidence boundaries
Connected test drives actual ceremony WSGI/UI endpoints, signed-RSA provider
fixtures, explicit private authorize/review/promote, real AEAD bootstrap reader,
and existing login core to a session. Browser/core persistence uses explicit
in-memory fixtures; private DBAPI SQL is scripted. Provider transport is fake.
It is NOT a real PostgreSQL/Google/Render/Android or JavaScript-engine execution.
The test proves wiring, not durable deployment or live authority.

Reproduce focused selection from nexus_integrado:
`PYTHONPATH=.:tests ../../operator_session_pr63/.venv/bin/python -m unittest test_google_operator_ceremony test_google_operator_ceremony_admin test_identification_host_routing -q`

Local results: 19 focused tests PASS. Same 50 previously selected host modules
plus two new ceremony test modules: 726 tests PASS, zero skips/failures/errors.
This remains a named 52-module selection, not every test in the repository.
Full host startup tests use the complete source tree, without fallback imports.
The three inherited fixture fixes from85f3695 are preserved. Host routing changes
remain exactly the two import/condition lines; byte reconstruction against old
host ef2dfac033774d897363e7dce5343513b8ff13b0 still passes.

Independent review reproduced 19 focused / 726 selected tests with zero external
attempts. Additional probes rejected wrong/missing Origin, bad CSRF and expired
bootstrap at the actual DB deadline; build_ceremony construction made no DB I/O.
The connected test injects components, while the additional factory probe covers
construction only; do not represent it as full factory-to-real-PG execution.

## Operational UI closure
A same-origin POST /operator/enroll/reset with the non-simple
X-Nexus-Pairing-Reset:1 header rotates only the inert pairing cookie and clears
pending preauth/start cookies. Foreign/missing Origin or header is rejected;
GET cannot reset. There is no CORS permission. Existing authenticated session
cookie, grants and server records are untouched. The new pair requires a NEW
private authorization; no reactivation/upsert. The page provides a reset button.

Actual successful identification callback renders “awaiting human approval”; an
actual successful login callback renders “session created; this does not consent
to Google Calendar”. These statuses derive only from validated downstream
callback results, never query flags. No subject/code/token is rendered. The
same-origin script removes callback query from browser history; protocol and
server log redaction requirements remain. Failed callbacks never render success.

After this two-point UX delta:21 focused tests PASS; 728 tests in the same
52-module offline selection PASS, zero skips. No real browser JavaScript engine,
Google, Render or PostgreSQL operation has been proven by these tests.
