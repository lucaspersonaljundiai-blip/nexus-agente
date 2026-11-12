# Inert two-hour preparation (draft, not deployed)

This change does not supply a private terminal, network access, Google consent,
or administrator authority. It is compatible with an authorized private cloud
terminal; it does not require a personal computer. Never use a public HTTP
terminal, build/startup hooks, or fake TTY to satisfy the private ceremony.

## Flow

In a real authenticated private terminal with the existing restricted context:

    python -m nexus_adaptacao.google_operator_ceremony_admin authorize --prepare

1. Copy the intended browser's public pairing identifier (existing copy button).
2. Prepare dependencies, connection and human availability before declaring ready.
   No DSN is read, no database call occurs and no authority exists during this wait.
3. Enter the readiness phrase within two hours. Both monotonic and UTC elapsed
   time must be nonnegative and strictly less than 7200 seconds.
4. The ORIGINAL authorization confirmation and hidden DSN prompt still follow.
5. Authorization creates the ORIGINAL five-minute challenge. Review and final
   subject/context approval remain separate, protected, human operations.

Cancellation, a missed deadline or a changed/reset browser pairing requires a
fresh preparation. No retry, renewal, overwrite, auto-approval or expiry extension
is performed. EOF aborts. A stalled terminal prompt may stay visible after two
hours, but cannot authorize after the deadline. The preparation countdown is not
an authentication lifetime.

## Security review required

The inert HttpOnly/Secure/SameSite=Lax possession cookie is retained for 7200
seconds rather than 900. The server continues revalidating DB challenge, candidate,
bootstrap and session lifetimes independently; none are changed. This increases
the retention/exposure window for a browser-binding secret. Entropy, HMAC context
binding, reset rotation, single-use checks and final consent are unchanged.
Cookie Max-Age is client retention and is refreshed by page visits, NOT an
absolute server-enforced authorization lifetime or proof of identity. Even a
client retaining the cookie longer gains no bypass of the DB guards.

Do not present this feature as a two-hour admin approval. It only delays starting
the short sensitive ceremony until people are ready. It cannot rescue an already
expired candidate. Independent security review and normal deployment authorization
are required before live use.

## Validation

Offline Python tests exercise readiness boundaries, suspension/wall-clock drift,
cancelled/malformed input, terminal requirement, original confirmation after
readiness, prohibition on prepare for review/approve, and inert-cookie attributes
with zero dependency calls. Existing private adapter tests still validate the
five-minute bound, replay rejection and exact-subject final approval.

In the local assembled LIVE dependency fixture, the connected ceremony test
test_browser_private_identification_approval_then_first_login returns 403 instead
of 200 at identification callback. The SAME failure occurs with unmodified LIVE
ceremony and admin modules. This is unresolved baseline/fixture evidence, not a
successful end-to-end test. No real DB, Google login or deployment was exercised.
