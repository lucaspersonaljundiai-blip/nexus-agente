# One event private technical probe

Owner approval in the active conversation: temporary transfer of the Agenda
service's existing OAuth client secret to `nexus-pilot-private-setup`, one WRITE
refresh, and one fictional Calendar event within a 20 minute authorization.
The owner's response was “Sim”. No production or patient communication is approved.

`scripts/private_calendar_probe_once.py` implements this narrow administrative
task. It does not impersonate an authenticated operator, patient confirmation,
normal booking workflow, finite family-pilot supervisor or DrainGuard. Those
interfaces are not substituted or weakened. This is a technical Calendar probe,
not evidence that the WhatsApp booking flow is complete.

The existing broad WRITE policy remains byte-for-byte unchanged, including
expired validity, disabled CREATE/refresh, consent references and revision.
A separate admin-owned one-event approval, exact immutable intent and deadline
are persisted in the test database before any provider request. No runtime
permissions are added to that journal. The approved principal must still be
active and the original encrypted policy must retain clinic consent and no
revocation/pause. Existing OAuth credentials must match the account, calendar,
scope profile and current test host's OAuth client exactly.

Fixed event: `NEXUS - TESTE FICTICIO`, 14 November 2026, 10:00–10:05
America/Sao_Paulo (13:00–13:05 UTC), existing bound test group calendar only.
The stable event ID derives from the binding and approval, never random retries.
No attendees, recurrence, WhatsApp or email are configured; `sendUpdates=none`.
This grants no operational availability or clinical appointment.

The existing persistent WRITE credential lock is claimed before refresh; a
second invocation cannot claim it. Only the owned lock can be removed after
acknowledged credential persistence and a settled event result. Network, parse,
COMMIT uncertainty or a process crash retains the lock/journal for private
reconciliation. No automatic replay, timeout unlocking or grant deletion.
The full encrypted provider response is retained before scope/rotation checks.
Refresh uses one TLS request with unchanged scopes, no redirects/proxies/retries
and a 15 second hard deadline. Ordinary READ credentials and policy are untouched.

The event claim commits before Calendar I/O. Existing reviewed test-calendar
candidate/transport enforce target, body and single mutation. A second GET must
verify the event after any successful CREATE response. The durable journal
records the result before success is reported. A crash after mutation permits
only separately implemented GET reconciliation, never another CREATE attempt.

Execution is allowed only on the existing private free service and exact test
database/admin role through TLS/SCRAM. OAuth client credentials are removed
from the static server's start environment and from Render configuration after
the task. Build commands are restored to dependency installation afterward.
No paid resource, production release, supervisor START or new OAuth consent.

Focused tests cover real PostgreSQL immutable approval/deadline, replay and
terminal state rejection, denied runtime access, token rotation/scope/lifetime
validation, and COMMIT/provider uncertainty. This is not independent security
review or the full application suite.
