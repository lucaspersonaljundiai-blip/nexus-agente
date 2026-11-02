# Local waitlist preparation — default OFF, not delivery or reservation

Stack: PR189 reviewed product0911 + its frozen five increments. Existing files
were copied to waitlist-preparation-base before edits; parent must compare their
canonical published bytes when packaging. No previous tree/PR/remote was changed.
PR86/a92cd6f workflow/cascade/contact-policy contracts were read: explicit opt-in,
one slot,300-second preparation and no repeated patient/slot attempt are reused;
SQLite agenda, pseudonym sorting, already-booked-first and recursive cascades are
NOT imported. FIFO by DB adhesion timestamp + DB identity sequence is provisional
technical policy requiring explicit approval before activation, not clinical triage.

## Existing path, bounded new behavior
Trusted constructor flag waitlist_enabled=False is the only switch. No env/UI
activation, new endpoint, scheduler, doctor role, credential or transport. Opt-in
requires finite run and concrete shared runtime fence, current cancellation gate.
The existing signed Meta ingest recognizes exact text ENTRAR NA FILA / SAIR DA
FILA only when explicitly wired; ACEITO never enrolls. Ingest persists source
event then ledger on the same cursor; clinic/contact/source/time/current consent
are checked. Entry acknowledgement uses the existing ordinary reply mechanism;
it is not an invitation/offer and this increment performs no sender call. PARAR
withdrawal remains independent of READ/Calendar availability in the ledger hook.
No phone/body/token is added to the new ledger. Adhesion lasts only its run, not
300seconds. Old inactive entries cannot be resurrected by replay or a new JOIN.

After existing finalizer+notice have authenticated APPLIED DELETE, the SAME
transaction records an immutable vacancy, sourced from actual current occupancy
(first cancelrev1 or cancel-after-remarcarrev2). No READ network call or candidate
selection occurs after external DELETE. A missing schema/ACL/storage failure
still makes that transaction uncertain, so migration/ACL must be validated before
any opt-in; this is not claimed risk-free provider/DB atomicity.

The existing consumer attempts preparation at most every30seconds under a worker
lease. It uses the existing supervised READ refresh OUTSIDE SQL, verifies the
persisted evidence ID and query time, then rechecks config/currentREAD, run,
source event, explicit FIFO entry, consent and no active/pending/unknown booking.
An applied CREATE missing its shadow booking is blocked, never assumed free.
Only an exact currently approved/available matching slot is eligible. Contact
locks precede entry/preparation locks to avoid inversion with PARAR. Final DB
time after writes must still precede both300second expiry and appointment start.

Exactly one durable PREPARATION per cancellation and per patient/run; uniqueness
also records patient/slot. This stronger bound is deliberate, not an implemented
follow-on offer system. No Meta outbox row, message, Calendar write, booking or
hold is created by preparation. A prepared/unknown/expired attempt is never
reopened or transferred to the next person. An unattempted vacancy whose start
has passed closes terminally; a different cancellation may then be considered.
Unavailable vacancy/candidate does not fall back to an already-booked person.
Revocation invalidates prepared state when a valid tick can run; expiry/run or
READ failure may retain private historical rows, NOT grant delivery authority.

## Mandatory future DDL/ACL gate
family_waitlist_preparation_REVIEW_ONLY.sql creates three bounded ledgers, DB
sequence, provenance/applied-receipt FKs, immutable identity/history triggers,
monotonic state transitions, no-delete/no-truncate and literal clinic/run RLS.
It defaults ROLLBACK and executes no GRANT. Activation requires reviewed explicit
INSERT-column grants, SELECT, sequence USAGE and only status/withdrawal updates;
no table-wide write/delete/grant-option. Effective ACL/preimage and real FK/RLS/
row-lock/concurrency behavior are NOT validated yet; no migration was executed.

## Evidence and missing functionality
20 new offline tests plus97 existing focused tests:117PASS. Existing production
paths and real cancellation stages were used with SQL/HTTP doubles; provider
availability/authority in the new unit fixture is explicitly fake, not a real
READ authorization proof. The host wires the real current reader/scope/refresh.
Tests cover explicit action-after-event, dedup/PARAR/defaultOFF, appliedrev1/rev2
release versusUNKNOWN, FIFO, one attempt, active/uncertain booking exclusion,
READ failure/mismatch, exact availability, revocation, expiry, lost commit ACK,
postwrite-time rollback, run closure and host fence/throttle. No live PG/network,
provider, CI, publication, deployment or credential access occurred.

Unimplemented and NOT authorized: invitation delivery, acceptance, reserving the
prepared slot, clinical priority, cascading/reoffering, UI activation and live
rules. A future prepared-state consumer must revalidate all authority again;
these internal rows are not a user-visible offer or permission to contact anyone.

## Correção focal v2 — estado CREATE real
O predicado de exclusão usava `claimed`, que não é o estado do journal CREATE.
Foi substituído por `attempted`, preservando `staged`, `unknown`, reservas
ativas/pendentes e CREATE `applied` sem projeção de booking. O teste novo executa
o SELECT real em SQLite, com estados reais e isolamento clinic/contact; não usa
resultado booleano pré-programado. Isso não prova PostgreSQL ou concorrência.
Pacote v1 preservado, sem alteração, em `waitlist-preparation-review-v1-superseded`.
Validação v2: 21 testes focais; suite combinada 118 testes. Nenhuma ação externa.
