# Explicit 24-hour TEST authorization profile

Requested by the owner on 14 November 2026. Prepared in code; not an operational
approval receipt and not evidence that connected policies were renewed.

## Session lifetime

The server-owned setting `NEXUS_OPERATOR_PILOT_PROFILE=twenty-four-hour-v1`
creates a new, absolute 86,400-second application session after successful normal
Google login. It is accepted only for the two fixed current TEST origins:
`https://nexus-agenda-login-teste.onrender.com` and
`https://nexus-whatsapp-entrada-teste.onrender.com`.
Unknown profiles, non-HTTPS/foreign origins, and arbitrary numeric durations
are rejected. The default and `two-hour-v1` behavior are unchanged.

Existing sessions retain their original expiry. A fresh normal login is needed
after the approved deployment. No sliding extension occurs when a session is
read. Revocation, current-principal checks and CSRF/origin checks still apply.
The Google identity must be valid during login; the ID token itself is not
extended. The five-minute login intent/cookie deadline stays unchanged.

## Independent Calendar policy and operator scope

The existing private initializer accepts the separate explicit flag
`--owner-authorized-24hour-test-write-scope`. It forwards the exact profile
through coordinator, SQL stage and pure planner. The expiry is bounded by the
earliest of now + 24 hours, the authenticated session expiry and the current
human-approved configuration expiry. It never changes credential/consent
references or synthesizes approved configuration.

The old initializer's refusal rules still apply: existing scope rows, active
policy, changed revisions, paused/revoked/unconsented authority, or previously
enabled action flags require separate reconciliation. This new flag is NOT a
safe shortcut for the connected database's already existing scope. In particular,
the 17:44 BRT diagnostic found an expired WRITE policy and existing scope/config
rows; no issuer was run against those rows by this change.

## Finite pilot remains independent

The run duration still uses only `five-minute-v1` (300 seconds) or
`two-hour-v1` (7,200 seconds). No database window/approval constraint or private
custody duration is enlarged. The refresh adapter can compose with the new
session lifetime but still requires the existing private RUNNING fence, current
custodian heartbeat and per-operation admission. Without private custody a
request returns 503 before Calendar/Meta work. No automatic START, grant,
provider call or message is enabled by selecting the session profile.

## Validation and connected rollout

Focused tests cover signed login and resolver expiry at the absolute 24-hour
boundary, revocation, expired Google identity, the unchanged five-minute login
challenge, fixed test origins, unchanged legacy default, finite five-minute run,
missing private-fence refusal, configuration/session caps, and SQL-stage expiry
propagation with authenticated encrypted policy data. Provider/DB boundaries
are synthetic; complete CI and any connected actions require their own receipts.

Before an operational run: deploy approved exact code to the TEST login service,
set the explicit profile, perform normal login, reconcile the existing approved
configuration/scope/WRITE state under private authority for the chosen expiry,
then authorize and prove one finite pilot. A 24-hour login alone is not a
24-hour Calendar WRITE policy, credential refresh approval, or E2E result.
