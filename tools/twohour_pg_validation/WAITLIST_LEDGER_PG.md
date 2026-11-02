# Waitlist ledger — six planned PostgreSQL delta cases

LOCAL FIX PREPARATION ONLY; ZERO LOCAL POSTGRESQL EXECUTION. No installation,
server startup, publication, new CI, Render/Google/Meta action or real credential
access performed by this correction. Earlier authorized CI run41366780654 ran
six cases: case02 passed; five errored at the second JOIN because the fixture
reused MAE against PRIMARY KEY(clinic_id,role). The product provenance guard
correctly rejected the missing second contact. This fix has NOT been retested
in PostgreSQL.

Subsequent authorized CI run41368151099 passed cases01/02/03/04/06; case05
failed family_confirmation_shape because synthetic offer.id used I×32, outside
^[A-F0-9]{32}$. The current offer correction remains LOCAL and is not PG-retested.
Base product PR189 `0911ed2fffd19cea32f58ec0725ea19202e40131`; waitlist overlay
patch `b65c98b8cab15d8e1e40552af873be10d1fb6de9aa3b73f3a45d94a28e68c867`
was published in candidate357d489956605dc89fc429ba5e17050e8bdd9654.
This fixture correction remains LOCAL, not published, and changes none of the
product/PR files.

## Six cases prepared, not passed in PostgreSQL

1. Original psql migration default ROLLBACK leaves all three relations absent;
   explicit fixture COMMIT, real cancellation receipt hook records the vacancy;
   source/run foreign-key negatives, history DELETE/TRUNCATE/identity-update
   triggers reject across all three ledgers.
2. Default SQL deliberately grants nothing: runtime SELECT initially fails.
   Explicit fixture implementation of the COMMENTED proposal grants SELECT,
   only INSERT columns used by code, only mutable state/withdrawal columns, and
   entry identity-sequence USAGE. Positive INSERT, negative foreign clinic/run,
   forbidden UPDATE identities/DELETE/TRUNCATE/sequence UPDATE/grant options.
   These are fictional fixture grants, NOT a production-ready activation ACL.
3. FIFO uses insertion timestamp/identity rather than contact digest order.
   Two real backend sessions are scheduled: winning preparation INSERT is held
   uncommitted; pg_blocking_pids must identify the rival's exact blocking backend
   before release. One preparation only, second recipient remains active, and
   existing bookings/operations/receipts/outbox rows/provider call list unchanged.
4. PARAR bypasses calendar.begin, as real ingress does, and follows
   contact→entry→preparation order. Revoked consent plus withdrawal/invalidation are staged, tick is
   observed blocked by that transaction, then completes without deadlock or
   cascade. The internal PARAR hook does not request READ/config (an explicit
   rejecting callback checks this), not a claim about every outer endpoint path.
5. A valid synthetic CREATE journal is transitioned from staged to the real
   attempted state, with no ChangeStore booking: actual JOIN must reject it.
   READ failure cannot prepare; terminal UNKNOWN preparation/vacancy cannot be
   reopened, repeated or handed to the next recipient. UNKNOWN is fixture-injected
   terminal database state, not an automatic recovery feature of this adapter.
6. Failure after actual INSERT rolls back ledger mutations. Then actual COMMIT
   followed by simulated lost acknowledgement retains one preparation; a fresh
   adapter tick cannot duplicate or alter it, and no booking/outbox/provider
   effect occurs. This is local fault injection, not a provider/network test.

## Fixture truth boundaries

No previous 27/15/8/5/8/4/cancel6 suite runs. Existing guarded activation fixture
constructs prerequisites. Its explicit acknowledgement precedes connection and
same-connection database/current_user/session_user/version checks precede DROP.
Only fixed loopback127.0.0.1:55449, nexus_test, agent/fixture_private_owner and
fictional password fixture-local-only are used; runtime is a distinct
NOSUPERUSER/NOBYPASSRLS role. Hash checks precede reset. No arbitrary target env.

CREATE is previously applied synthetic history from the existing
manual_cancel_pg16.Case.seed(); it is NOT a real CREATE executor/Google proof.
The subsequent cancellation uses actual integration/claim/finalizer SQL and
fake HTTP. Its production _waitlist_release hook invokes actual record_release
on the same cursor after actual applied notice staging. The schema's actual
receipt/provenance FKs are retained. Initial cancellation HTTP is a fixture
bootstrap; tick itself never sends or reserves anything.

READ/config/availability/authorization are explicit fixture doubles. They provide
synthetic freshly timed evidence and one mapping for the released slot. No
persisted Google READ snapshot or current real consent is being proven. All
waitlist ledger SQL, transitions, actual FamilyWaitlistPG methods, current-window
checks, common advisory locks and occupancy projection are real when executed;
none of their query results are mocked. Hooks record_action are internal trusted
interfaces, not standalone authenticated endpoints: fixture JOIN obtains the
real ingest-equivalent outer occupancy advisory lock BEFORE contact/event rows.
Fixture PARAR deliberately has NO outer occupancy lock, matching the ingress
exclusion for PARAR. No altered lock ordering
is invented to claim or conceal a production deadlock.

The migration is executed with psql and explicit private_owner/pilot_clinic/
pilot_run variables for the fake target, not by stripping psql guards. Source
bytes stay default ROLLBACK. Only explicit fixture commit changes its FINAL
ROLLBACK to COMMIT. The product SQL has only COMMENTED ACL recommendations;
proposed_fixture_acl is an explicit, isolated interpretation that needs separate
real activation design/preimage review. Owner-role tick cases do not prove every
existing runtime privilege needed by complete ingress/consumer composition.

## Future execution requires separate authorization

Existing disposable postgres:16.15 service and psql16; loopback55449; exact frozen
candidate checkout; existing private_maintenance/requirements-worker.txt and PG
requirements; one manual-only job capped at10 minutes, contents:read, no secrets,
no providers/deployments. Do not publish or dispatch this proposal implicitly.

    NEXUS_ALLOW_DISPOSABLE_PG=fictitious-local-service-only \
      bash tools/twohour_pg_validation/run_waitlist_ledger.sh

Local checks are syntax, clean-venv candidate imports, discovery of exactly six
cases, manifest hashes and missing-ACK prevention of reset only. No PostgreSQL
server was started or retried; prior sandbox socket restrictions were not bypassed.

## Fixture registration correction

The fixture now allocates unused MAE/IRMA/ESPOSA roles, retaining the baseline PAI.
Existing contacts must retain an eligible role and true consent; exhaustion fails
explicitly. No contact INSERT uses silent ON CONFLICT. Exact registration and
event-sender postimages are verified. The attempted CREATE booking uses the
registered contact role rather than a hardcoded MAE. Product/schema/guards remain
unchanged. At the previous role-fix freeze, five SQLite/offline fixture tests
passed (not PostgreSQL): old
collision reproduction, actual case sequences/repetition, exhausted roles,
revoked/nonpatient/event-collision negatives, and attempted-booking role identity.

## Attempted-CREATE offer correction and complete local audit

The remaining synthetic offer now uses uppercase hexadecimal A×32, complete
created/expires/TTL/options metadata and the actual pure `_read_offer` validator
before INSERT. No menu/session flow, product guard or constraint is changed.
The existing `_encode` validator checks the typed CREATE binding; snapshot hash,
event identity and slot membership remain consistent. Journal insertion is
staged/revision0/attempted_atNULL and transitions to attempted/revision1/nonNULL;
event_id/etag are required only for applied, never fabricated here.

Audit covered booking PK/contact uniqueness; confirmation clinic/contact/v/id,
sender-event FK and immutable identity; journal PK/booking/source/slot uniqueness,
booking/event FKs, JSON/fingerprint/digest shape, state/revision/timestamp checks
and legal staged→attempted transition; absence of a ChangeStore booking; and
remaining READ-failure/prepared→unknown/no-reopening assertions. No further
concrete defect was found statically; this does NOT guarantee a future PG pass.

Seven focused offline checks passed on the corrected fixture: four role/source
regressions plus three offer/journal tests. The latter execute the actual fixture
against SQLite with CHECK/FK predicates extracted from source DDL and explicitly
translated regex/JSON dialect, and run actual product offer/binding validators.
Original I×32, mismatched clinic/contact/version/event and invalid journal states,
revisions/timestamps are rejected. PostgreSQL trigger execution, concurrency and
remaining case05 completion still require the separately authorized real-PG run;
SQLite translation is not PostgreSQL evidence. Prior five real-PG passing cases
remain historical evidence for their exact previous candidate, not six passes.
