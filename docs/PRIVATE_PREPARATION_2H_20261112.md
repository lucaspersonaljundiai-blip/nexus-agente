# Inert two-hour preparation (draft, not deployed)

This CLI feature does not supply a private terminal, network access, Google
consent or administrator authority. An authorized private cloud terminal can
use it; it does not require a personal computer. Never fake a TTY or expose a
public administrative console.

## Flow

    python -m nexus_adaptacao.google_operator_ceremony_admin authorize --prepare

1. Preparation waits for readiness BEFORE collecting any pairing identifier,
   keys or DSN, and without database access.
2. Enter the exact readiness phrase within two hours.
3. Only NOW open /operator/enroll, select New pairing and copy that fresh
   browser identifier. Do not reuse the pairing from before preparation.
4. Original private authorization confirmation and hidden DSN input follow.
5. Both monotonic and UTC deadlines are checked again just before constructing
   the private operator and calling authorize. Expiry fails closed.
6. The existing five-minute identification, private review and exact-subject
   approval remain unchanged.

No preparation state is saved in the browser or database. The cookie remains
900 seconds, with unchanged entropy, HttpOnly/Secure/SameSite flags and reset.
The challenge/candidate/bootstrap/session TTLs and single-use guards are NOT
changed. This is preparation before pairing, not a two-hour approval.

The preparation clock is not reset by READY. If gathering the fresh pairing and
DSN crosses the deadline, restart preparation; there is no automatic authorization.
A stalled prompt may remain visible after timeout but cannot authorize.
No claim is made that CLI can prove the pasted identifier is freshly generated:
the fresh-browser step remains an explicit operator prerequisite. The runtime
still enforces browser binding and all database expirations.

## Threat analysis and limitations

An earlier draft extended cookie retention and started the CLI timer after
pairing. Independent review correctly identified timer misalignment. That design
was removed: no public runtime or cookie modification remains.
Preparation consumes no authority and records no secrets. Both elapsed and wall
clock checks reject suspension/time rollback. Readiness is not final consent.
The original private confirmation and human subject/context review remain mandatory.
No retry, overwrite, auto-approval or expired-candidate rescue is provided.

Existing inability to obtain an authorized private terminal is NOT solved.
Independent review and normal deployment authorization remain necessary.

## Validation

20 targeted offline tests pass (preparation + private adapter + browser reset).
Tests cover boundary/cancellation, wall-clock movement, TTY requirement, readiness
without original authorization, prohibition of prepare for review/approve,
rechecking the deadline after READY, and unchanged inert-cookie attributes.

The broader assembled LIVE fixture has an existing connected-ceremony callback
failure (403 versus expected200), reproduced with unmodified LIVE modules.
It is unresolved fixture/baseline evidence, not a successful integration test.
No live DB, Google login, network change, credentials or deployment was involved.
