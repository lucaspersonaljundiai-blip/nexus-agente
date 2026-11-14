# NIA: recorded questions in the existing pilot dialogue

The owner welcome test in PR #235 proved 30 uploads and one actual delivered
audio. This change connects recorded audio to the existing family pilot sender
and signed ingress. It does not activate a service or change the Meta webhook.

## Resulting behavior

With `NEXUS_FAMILY_RECORDED_AUDIO_ENABLED=1` on the reviewed integrated host,
an enrolled and consenting patient can send `AUDIO E TEXTO` or `SO TEXTO`.
Accented versions work too. These are exact text commands; a button caption,
transcript or guessed intent cannot change preference. The preference and
current event locator commit in the same existing ingest transaction as the
reply and audit record. Ordinary messages start with audio disabled; renewed
consent resets any prior audio opt-in. A duplicate webhook does not reapply it.
STOP retains the existing consent-revocation path and does not depend on the
new preference table being available.

Only after the existing text/button sender has persisted provider acceptance
does its optional continuation consider audio. The continuation independently
re-reads consent, patient role, preference, session, latest event, exact prepared
copy, text acceptance and receipt link, the finite test window and the signed
message timestamp. It takes the existing participant/session/preference/window
row locks and retains them through the audio call. A changed turn, text-only
preference, STOP, stale timestamp or uncertain companion text suppresses audio.

The current supported recordings are deliberately explicit:

| Persisted dialogue output | Recording |
|---|---|
| First consultation or return question | 3 |
| Whether the patient has exams | 4 |
| Explicit audio-and-text opt-in acknowledgment | 28 |

Exact copy and current stage must agree. No approximate text matching is used.
No recording that invites audio input, announces professional approval,
confirms a booking/change/cancellation, claims a human handoff, or promises a
waitlist/reminder can be selected by this continuation. Their required backend
facts are not supplied by the current questionnaire. The already delivered
owner welcome recording has no verified script in the catalog and is not
automatically reused here.

Audio uses the existing pinned media registry and operator attempt/result/
receipt semantics. `nia-<source-event-HMAC>` is its stable request ID. Attempt
claims commit before provider I/O. Uncertain audio results leave the accepted
text intact and never request another text or audio send. Signed single-status
Meta receipts can correlate the family audio in the operator ledger, including
after participant STOP. Accepted, delivered and read remain separate facts.

## Deployment boundary

This code remains OFF and has not been deployed. The active inbound-only
receiver must remain unchanged and must not receive sending/Google secrets.
No credentials were copied and no WhatsApp or Calendar operation was made in
this change. The existing family sender still rejects the owner's number;
this change does not invent a family role or silently remove that restriction.

The new preference DDL is `family_recorded_audio.SCHEMA_SQL`. It is never run by
ingress, a send, import or constructor. Before activation, administrative review
must provision that exact table and explicit runtime privileges, inspect existing
operator ledger tenancy/ACLs, and allow only registry reads for the runtime.
Do not grant the runtime upload, general admin or broad operator capabilities.
The new pre-send catalog check requires the existing runtime role and exact test
database, plus effective column privileges for attempts, results and receipts.
Missing schema/permissions suppress audio; no runtime repair is attempted.

The ordinary Graph transport has per-operation socket timeouts and bounded
response bytes. It does not provide the private main-thread harness's SIGALRM
wall-clock bound in a threaded host. Slow-provider behavior and lease lifetime
must be reviewed and measured before enabling this continuation.

Remaining full-acceptance work includes an authorized one-owner integrated
host path, speech input/transcription, professional approval before patient
confirmation, live remarcação/cancelamento/duplicate proofs, and the already
documented waitlist/briefing requirements. No live or production readiness is
claimed by this PR.

## Validation

The combined existing family, Meta webhook, recorded-audio and operator-sender
regression ran **530 tests: 529 passed, one skipped**. The new module contributes
20 tests, including two real socketless PostgreSQL tests for exact preference
DDL/defaults/FK/privileges and the actual parameterized UPSERT/reset sequence.
The suite exercises real HMAC verification and existing text-sender continuation,
late/unknown provider results, latest-turn checks, source timestamps, default-off
behavior, opt-out, owner exclusion, role/phone gates and persistent audio claim
deduplication. Meta HTTP and general dialogue storage are mocked where specified.

The additional concurrent PostgreSQL lease test could not run: the execution
host rejects listening Unix sockets with `Operation not permitted`. It is
retained for an environment that permits a disposable PostgreSQL server.
No concurrent database lease or live dialogue audio proof is claimed here.
This is a targeted regression set, not the entire repository suite or an
independent security review.
