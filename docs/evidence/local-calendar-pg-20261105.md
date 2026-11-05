# Local PostgreSQL Calendar acceptance — 2026-11-05

## Reproduced blocker and correction

The actual signed journey reached confirmation and PostgreSQL rejected the common reservation INSERT. The existing local role deliberately lacks INSERT on `trinity_test_booking_claim.event_id` and `occupancy_release_json`; the shared CREATE producer nevertheless listed both with NULL values. SQLite/scripted tests did not enforce those column privileges.

`PilotSharedCreateAuthorityPG.prepare` now omits those two later-stage columns, uses their official NULL defaults, and reads the new row back on the same transaction to reject unexpected non-NULL defaults before staging the journal. No RLS weakening, credential change or expansion of those INSERT rights. The test cursor now honors the SQL's actual column list. Two regression cases cover minimum INSERT scope and rejection of changed defaults.

Focused shared CREATE tests: 13/13 PASS. Full suite: **3596 tests, zero failures/errors**, 90.403s, Python 3.14.4. This supersedes the prior 3594 count; two additional tests account for the difference. Existing ResourceWarning diagnostics are not suppressed. Python replacement is not justified by these results.

## Real PostgreSQL synthetic journey

`scripts/local_db/validate_calendar_local.py` uses new disposable databases and official schemas. A test-data builder creates fictional encrypted operator/session/READ/WRITE/configuration records under synthetic keys only in those databases. Runtime login, TLS/SCRAM, SQL, transactions, AEAD decoding, policy repositories, READ and WRITE vaults, shared scheduling authority, signed WSGI receiver, bounded queue, ephemeral recipient handoff, worker and sender are actual project implementations. Only provider HTTP responses are simulated; the test driver drains the real queue explicitly. No real supervisor START, OAuth ceremony, provider credential or service activation.

Both normal execution and loss of CREATE response passed:

- Protected configuration and Google READ snapshot produce a persisted 300-second offer.
- Explicit selection performs a fresh READ and creates no booking.
- Second decision creates one booking, one common held reservation and one simulated Google event.
- Journal reaches `applied` before the patient confirmation is released.
- A signed delivery receipt is correlated with the exact patient response.
- Committed inbound evidence is visible from another authenticated connection before ACK.
- Replay causes no duplicate event or message. A completed confirmation replay currently returns 503/reconciliation_required from the handoff; this is a limitation, not transparent retry success.
- After simulated lost POST response plus unavailable reconciliation GET, the journal/common claim remain unknown/held and no final confirmation is sent. A later explicit worker recovery uses GET only, reaches applied and releases the single prepared confirmation. This is tested explicit recovery, not an automatic scheduler claim.
- Foreign opaque authority binding is hidden by RLS even when the caller changes its clinic setting; runtime cannot UPDATE authority.

Normal case: 9/9 checks. Loss/recovery case: 10/10 checks. Each database was removed after its test; no persistent pilot data was used.

## Separate professional/operator channel

`scripts/local_db/validate_operator_channel.py`: **10/10 real PostgreSQL checks PASS**, with Meta HTTP simulated and signed receipts entering the real webhook. Covers runtime TLS, unauthorized caller/recipient refusal before write/send, accepted versus delivered distinction, bad signature refusal, durable correlated receipt before ACK, duplicate/payload-conflict protection, two concurrent callers with one send, uncertainty without resend, disabled channel and foreign-clinic read/write denial.

The two tables come directly from `operator_whatsapp_send._SCHEMA`; provenance is in `operator_channel_sources.json`. The exact additive artifact was tested in the disposable database, rehearsed with ROLLBACK locally, then committed to `nexus_pilot_local`. Runtime can SELECT/INSERT within nexus-piloto and update only attempt state/provider digest/error. No credentials or data rows were added; the channel remains disabled.

**This is a separate recipient channel, not an implemented automatic booking-to-professional bridge.** MEDICO was not added to the patient allowlist. There is no professional receipt tied to the Calendar booking in the combined journey yet; full integrated acceptance remains pending.

## Cleanup containment and final state

The latest real-PG adversarial proof covers normal success, intermediate failure and repeat execution: in all three cases a separate same-clinic row inserted after precheck survives, and the execution database is removed. Four disposable databases (including the independent-writer surrogate) were removed. Original cleanup-by-clinic is never re-executed. Independent review remains requested; no claim of completed external review.

Read-only final inventory: **45 tables, all ENABLE/FORCE RLS; zero persistent data rows; runtime still non-admin/non-BYPASSRLS; zero disposable databases remaining**. Live server remains loopback with health alive=true, production_ready=false; supervisor/OAuth remain off. Health is not operational acceptance.

A read-only connector lookup found the existing calendar named NEXUS — Testes. That connector authorization is not an OAuth credential for the local NEXUS application. Private application client/keys/bindings/origin/service configuration, authenticated consent/enrollment and narrowly scoped live authority are still absent. A request for the location of an existing private OAuth configuration file is pending; no secret was requested in chat.

Reproduce, as local maintenance owner, with PYTHONDONTWRITEBYTECODE=1:

- `.venv/bin/python scripts/local_db/validate_rehearsal_isolation.py`
- `.venv/bin/python scripts/local_db/validate_calendar_local.py`
- `.venv/bin/python scripts/local_db/validate_operator_channel.py`

Evidence values: [JSON](local-calendar-pg-20261105.json). No Render, production, external OAuth/Meta mutation, real message/event, public exposure or new cost.
