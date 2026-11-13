# NEXUS WRITE enrollment candidate (not deployed)

Source base1ec1bebc; existing READ identity and application guards preserved. Routing patch admits exactly five existing WRITE enrollment routes only when flag1 and exact calendar/binding checks pass. No CREATE/cancel/refresh endpoint added.

Administrative one-shot authorizes enrollment only, with private exact approved binding and absolute deadline<=2h. It does NOT construct browser context or satisfy Google login/CSRF; existing OAuth begin/complete still require those. Function4b1d106f passed isolated PG18 ACL,rollback,replay,reference and runtime-read tests. Source-copy logs are sanitized local evidence, not live Google proof.

## Wrapper is intentionally NOT runnable
Published wrapper is sanitized pending template a59e9dda. Binding, database owner/server and port, approval reference, deadline, enrollment reference, digest and key id are None. It fails before prompts/network. Private deployment wrapper must pin these after actual explicit user approval, be reviewed and hashed again; never calculate authorization from arbitrary request/env input.

Existing host keys must remain private. Any transit to private admin worker requires explicit approval and supported hidden getpass route, TLS/SCRAM, no files/logs/chat. Byte lengths and local decrypt roundtrip do not prove origin. Never obtain HttpOnly cookie through browser scripting. Post-check proves exact encrypted policy+target, not browser login/runtime auth.

## Installation sequence, only after separate approvals
1 Review branch, do not merge or auto-deploy. Pin exact commit for existing test host.
2 Verify actual configured origin and existing Google client callback list. Required WRITE callback path /operator/calendar/write/callback; preserve READ/login callbacks. No guessed hostname.
3 Deploy routing patch to existing isolated host with WRITE flag0. Reuse plan/DB/runtime; no production service change.
4 Prepare one exact mapping, approved administrative deadline/reference and secure transient key custody. Seal/review wrapper; execute only once after readiness. No policy renewal or replay after unknown ACK.
5 Verify new policy with fresh target guard+decrypt, CREATE=false,refresh=false; then activate mapping/flag1 if explicitly approved.
6 User performs personal Google consent immediately. Scope calendar.events may cover accessible calendars; application restriction is exact test calendar, not a provider single-calendar scope. Refresh material may be encrypted but refresh automation stays disabled.
7 Confirm encrypted receipt only; no event, WhatsApp message or production change. Suspend temporary admin worker.

Render env APIs can trigger deployment of branch HEAD despite auto-deploy being disabled. Prefer supported Save only then explicit immutable-commit deploy. If not available, disclose restart/deploy consequence and pin target before changes.

## Costs
No new paid service, plan, API or purchase is requested by this candidate. Local preparation creates no new hosting charge. A future existing private-worker activation may accrue its normal prorated compute usage; amount and remaining approved cap must be checked before activation. Do not claim zero total spend or a precise completion price without billing evidence. This branch push does not run deployment or manually start CI.

## Evidence and exclusions
Host13 and pending3 tests pass; administrative encrypted postcheck4 tests pass independently. Offline/PG tests do not demonstrate registered Google callback, live enrollment, session readiness or event creation. Existing schema installation is a distinct earlier operation and must not be repeated.
