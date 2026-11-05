# Opt-in applied CREATE to professional notification

Base: PR #221, commit `264210e4dc67e5f646c48b0583b692ff6b7fd4cb`.
This candidate is disabled by default. The sections below preserve dated validation history; statements about the unavailable PC terminal or unexecuted PostgreSQL refer to those earlier sessions. Current local evidence is in `completed-change-replay-pg-20261105.json` and `professional-notice-redelivery-pg-20261105.json`. No operational provider integration is certified.

The existing same-process handoff now has an optional CREATE-only continuation after its patient sender. The continuation uses the existing separately configured operator/professional sender and its durable attempt/receipt tables. It creates no new schema or grants and does not add the professional to the patient role allowlist.

The bridge checks a committed `applied` CREATE with a nonempty Google event ID/etag and matching clinic, operation, contact, source event and booking/event joins. The handoff rechecks its live operator authority and deadline. Both checks repeat after the professional claim, immediately before the provider call. A configured professional destination equal to the patient is refused. The notice contains fixed test-only wording, without patient name, clinical briefing, raw booking identifiers or time details.

Request identity is `booking-notice-v1-` plus SHA-256 of the canonical `[clinic_id, operation_id]` tuple. It is not derived only from booking_id. The first durable claim binds the exact recipient/payload digests; changed configuration or wording conflicts rather than resends. The fixed v1 text is never rebuilt from mutable booking details. Provider acceptance and signed delivery remain separate states.

The new `send_once(..., pre_http_check=...)` hook defaults to absent for existing manual operator sends. When supplied, a failed/raising authority check after claiming does not release that claim. No send is retried on unknown outcome. A professional failure is returned as separate reconciliation status and does not erase the already observed patient result.

## Validation performed in this session

Python 3.12, isolated source copy fetched at the exact base SHA. Command from the task workspace:

```sh
PYTHONPATH=test-deps:review/nexus_integrado:review/nexus_integrado/tests python -m unittest discover -s review/nexus_integrado/tests -q
```

Result: **163 tests, 0 failures, 0 errors, 2.617 seconds**. This is the downloaded relevant subset, not the entire project's reported 3596-test suite. It includes 16 new tests (11 bridge, 5 actual handoff integration) and 147 existing tests. SQLite transactions implement the selected repository fixtures; Google/Meta HTTP, authority records and maintenance are simulated. psycopg was installed only in the disposable remote test directory for importing the existing SCRAM module; no database connection or local-PC package installation occurred.

The integrated success test uses the real worker, CREATE journal, patient sender, professional sender and SQLite persistence for one operation. It checks durable `applied` before the professional send, patient acceptance already persisted, a distinct professional recipient, one Google POST, one professional attempt, no second handoff dispatch and a separately correlated professional delivery record. Receipt payloads are passed to the existing internal verified-status handler as synthetic trusted fixtures; this test does not prove the external webhook signature boundary or any real provider receipt.

Adversarial tests cover disabled gates, staged/unknown/rejected journals, missing event/etag, wrong source/contact/operation/clinic, missing booking linkage, patient destination reuse, authority revocation after claim and after patient send, identical concurrent requests, changed destination, two operations on one booking, Google unknown before either sender and professional unknown with no resend. Existing handoff signature/expiry/authority and operator sender tests remain passing.

## Activation and remaining limits

Both `NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED=1` and the existing `NEXUS_OPERATOR_WHATSAPP_ENABLED=1` are required, along with the complete existing single-recipient operator configuration. No flag, credential, account binding, callback, recipient authorization or database privilege was configured by this candidate. Do not enable these flags merely to run automated fixtures. Actual messaging and Calendar operations still require the named test recipients, private OAuth configuration, applicable authorization and a session with local terminal access.

This bridge has no recovery daemon or delivery guarantee. A crash after patient sending and before the professional claim can leave the professional notice absent. An uncertain or claimed professional attempt is never automatically retried; operator reconciliation is required. Text/destination changes after an earlier claim are refused, not silently migrated. Cancellation/remarcação notifications are not implemented here; the cancellation journal is deliberately excluded from this CREATE notice. Independent PostgreSQL role/RLS validation, full-suite execution, review and the real signed/provider journey remain pending. No E2E/M0 approval is claimed.

No production change, merge/deploy, real supervisor START, real message, Google event, public exposure, Render reactivation or paid service occurred.

## PostgreSQL rehearsal preparation — subsequent session

Prepared `scripts/local_db/validate_professional_notice_local.py` and an opt-in `professional_notice=True` mode in the existing Calendar journey. The default Calendar validator behavior remains off for the professional bridge. The new mode installs the existing reviewed professional schema only inside the verified exclusive disposable database, then reuses the real protected authority/worker/journal/senders. It requires the professional HTTP fixture to observe a committed applied journal and persisted patient acceptance, then submits invalid and valid signed professional delivery webhooks. Successful output requires separately correlated patient/professional receipts, no duplicate on confirmation replay, verified cleanup and zero remaining disposable database.

Safety tests: six new offline tests cover persistent/injected target rejection before I/O, exact schema guard, exclusive transactional retargeting, rejection of unsupported recovery mode/nonboolean flags, required same-journey checks, and cleanup before sanitized success output. Eight existing scope tests were also brought into the relevant regression subset. Final subset: **177 Python tests PASS, zero failures/errors, 2.180 seconds**, including 22 new tests across the candidate (16 bridge/integration + 6 runner safety). Syntax/import checks of both runner modules passed. This does not supersede the earlier run; do not add the two counts.

**The PostgreSQL runner has not been executed.** No PostgreSQL binaries are installed in this remote session. An attempted package-index update failed on system setgroups/setuid restrictions before installation. No restriction was disabled or bypassed, and no remote/local database was started or modified. The 177 passing tests include mocks for runner maintenance and cleanup, not a real PostgreSQL or RLS acceptance.

Exact next action in the session with the PC's authorized Windows/WSL terminal: inspect the checkout and preserve uncommitted work; obtain this PR revision in an isolated checkout; use the existing local venv and restricted private DSN to run:

```sh
sudo .venv/bin/python scripts/local_db/validate_professional_notice_local.py
```

The default private configuration path is `/home/lucas/.config/nexus/pilot.json`; a different existing private path may be passed via `--config`. Do not paste its contents into logs/chat/GitHub. The script uses the persistent database URL only to verify the local role/TLS/SCRAM settings and derive a new exclusive database URL; all fixtures and added schema target that disposable database. Owner maintenance and synthetic authority are test fixtures only, not enrollment or runtime grants on the persistent pilot. Even a passing real PostgreSQL rehearsal remains a simulated-provider development test, with no operational OAuth/Meta START or real E2E approval.


## Patient acceptance continuation fix — 05 November 2026

Reproduced NEO finding #79/6667121702 before the fix: two adversarial handoff tests failed because the professional transport was invoked after patient uncertainty or acceptance without a durable receipt link. The CREATE worker and journal were real application code over translated SQLite; no provider was contacted.

The handoff now requires both patient result fields `meta_accepted is True` and `receipt_link_persisted is True` before calling the professional bridge. Otherwise it preserves the patient result, reports professional reconciliation with zero external attempts and no retry, and leaves the one-use handoff consumed. Acceptance is still not delivery. The default-off and cancellation paths are unchanged.

Four regressions were added: uncertain patient result; accepted but unlinked result; actual patient transport timeout with durable unknown state and zero professional claims; actual patient receipt-write failure after provider acceptance. Each rejects replay. Existing success still checks durable patient acceptance, distinct professional recipient and separately correlated receipt.

Validation in isolated local source copy based on the previously fetched PR revision, with changed files checked against remote e9c1879: family subset **384 PASS**, 7.324s; focused handoff/notice/sender/runner subset **56 PASS**, 1.381s; lifecycle/local-preflight/isolation subset **77 PASS**, 0.406s. These overlapping subsets must not be added. Not a full-suite pass. Google/Meta and authority remain synthetic; PostgreSQL was not executed.

Environment check: PostgreSQL 16.2 binaries exist in an earlier dependency directory, but normal `runuser -u nobody -- id` fails with `cannot set groups: Operation not permitted`. No UID restriction bypass, root PostgreSQL, package-protection change or cluster modification was attempted. PC terminal/private configuration and real PostgreSQL role/RLS/provider acceptance remain unproved. An independent review was requested on PR #222 (#issuecomment-6667279177); no completed review is claimed. No persistent data, credentials, provider messages, service activation, deploy or cost.


## Full regression and exact completed-confirmation replay

The first full run exposed incomplete checkout/dependencies and a test-fixture issue: import-safety tests can reload the patient sender, so the revocation test now patches the current module used by the handoff. No runtime authority check was weakened. After preparing the exact sources/assets and dependencies, all 3618 then-existing tests passed.

Added a read-only duplicate ACK proof. The signed button must match the immutable original offer HMAC, clinic/contact/source and canonical CREATE binding; the journal must be applied with event/etag, the patient output durably accepted with a correlation row, and (when enabled) the professional attempt must have the expected recipient/payload digests and persisted acceptance. Unknown, unrecorded or mismatched results still return 503. This path does not capture recipients, publish jobs, claim attempts, contact a provider or send again. An expired original offer is used only as immutable identity evidence, never as permission for a new booking. The PostgreSQL runner now requires exact 200/no-effects replay rather than accepting either 200 or 503.

Final integrated full suite: **3632 tests PASS, zero failures/errors/skips, 93.166s**, Python 3.12.14 with the exact hosted-demo dependency pins (psycopg 3.3.6, Google Auth 2.62.0, oauthlib bridge 1.5.0, cryptography 50.0.2). Ten new completed-confirmation tests plus the four preserved concurrent regressions; merged focused regression 52 PASS; cancellation/remarcação subset 47 PASS. The earlier candidate had 3628 PASS before the concurrent delta. These are overlapping subsets, not additive totals. Structured results and full-log SHA-256 are in `professional-notice-full-suite-20261105.json`.

All external provider operations in these tests are simulated. Real PostgreSQL rehearsal is still NOT RUN because normal nonprivileged execution is blocked by the remote OS. The Chrome Google Cloud read reached a first-use Terms screen, not the NEXUS client configuration; no terms were accepted and no free-trial/resource action was taken. No real account binding/OAuth/Meta configuration was changed. Before publication, concurrent commit bb1023ca237097e2ea89165e2896097ce7ab39f1 was detected. Its patient-acceptance guard, four regressions and evidence were preserved, and the replay proof was integrated on top rather than overwriting the branch. Independent security review remains requested, not completed. Required continuation: a session with authorized PC/WSL terminal access for the disposable PostgreSQL runner, and access to the correct existing Google Cloud project account. No production change, merge/deploy, supervisor START, external message/event or paid resource occurred.


## Unclaimed notice recovery through signed redelivery — local follow-up

`NEXUS_BOOKING_PROFESSIONAL_NOTICE_RECOVERY_ENABLED=1` is a separate literal opt-in, off by default. The existing professional channel gates must also be enabled. An original signed CREATE confirmation can retain work in the existing queue only if the patient confirmation was accepted with a durable reply reference and the professional request has never been claimed.

Recovery requires the protected change composition, current finite approved run/history, the original offer HMAC and unexpired TTL, live operator session/policy/credential, and the original active booking with revision zero, no pending change and consistent CREATE occupancy/provenance. The proof is repeated after the durable professional claim and immediately before HTTP. A failed check after claim leaves that attempt closed. Attempted, unknown, rejected or otherwise existing attempts never authorize another send.

The same operation-derived request ID and existing unique claim prevent duplicate professional attempts. Recovery performs no Calendar operation and sends no patient message. Completed-confirmation ACK remains a separate read-only path; its ability to recognize expired identity evidence cannot authorize recovery. The recovery entry retains digests and the signed button evidence, not a patient recipient.

This is redelivery-triggered recovery, not a restart daemon. Meta may not redeliver after receiving the original HTTP 200; the queue remains process-local. The PostgreSQL rehearsal injects an exception after patient acceptance and before the professional claim, not an operating-system process kill. The exact runner, test results, source hashes and cleanup proof are recorded in `professional-notice-redelivery-pg-20261105.json`.

No new schema, grants, credentials, endpoints, public exposure or production activation. Persistent pilot configuration and feature flags remain unchanged. Google/Meta and authority are synthetic in the rehearsal; the HTTPS address selected by the user and operational provider authorization remain external dependencies.


## Fresh-process redelivery rehearsal and local preparation

The subsequent local rehearsal now terminates an owned test child with SIGTERM after the WSGI response body has been consumed and a separate PostgreSQL connection proves patient acceptance plus its durable reply reference, with zero professional attempts. The parent joins that child, verifies the same committed state, then spawns a fresh host/worker/queue/handoff and manually supplies the original signed redelivery. Authority is seeded only once. Binding, offer, operation, run/history and original TTL remain unchanged; no Calendar request or patient confirmation is repeated. Exactly one professional attempt is accepted, with separately correlated signed delivery evidence. Another enabled replay creates no new effect.

Five exclusive PostgreSQL cases passed: this process-interruption scenario and the four previous CREATE/change/exception-recovery regressions. Sixteen offline tests passed, including nine new tests; another agent in the same session independently repeated those nine. Runtime code is unchanged from `965d974`; the earlier 181 runtime tests were not rerun as a new full suite. Exact results and source hashes are in `professional-notice-process-restart-pg-20261105.json`.

This proves handling of a manually redelivered signed event after process loss, not automatic Meta redelivery or autonomous recovery. WSGI response consumption is not a network receipt. Only test children were terminated, and all disposable databases were removed. The checkpoint is produced by fixed fictional fixtures and is not a generic sanitizer for arbitrary content.

Separately, the actual private local configuration received two new independent 32-byte protection keys and the existing public Google client ID, with owner-only backups and atomic updates. All 45 local tables were empty and no other client was connected before key preparation. No prior key was replaced, database data written, Google secret exported or service enabled. The official disabled preflight passes; the hypothetical supervisor preflight still requires HTTPS origin, client secret, verified bindings and approved service ID. See `local-oauth-preparation-20261105.json`. M0 remains incomplete.
