# Receipt paths: explicit migration, no operational DDL — LOCAL candidate

Base remote f8a7cf7e8250f894981df99e719a54a8eed94c0b; full-tree local base
7d14022dc099287de771e09a5337c3512340c60a. Four relevant source blobs were compared
with the remote tree before edits. Isolated branch:
fix/skynet-receipts-no-runtime-ddl-local-20261023, worktree operator_receipts_no_ddl.

## Exact scope
- family_pilot_receipts.py: new SELECT-only verify_schema; explicit complete
  install_pilot_runtime_schema migration. Existing receipt bind/record/inspect
  algorithms and low-level install_schema are unchanged.
- family_pilot_send_once.py: verify instead of install before claim/commit/HTTP.
- family_pilot_pg.py: ingest_pilot_message no longer installs session, booking,
  event, legacy status, window/audit or ledger tables. Applies verification first.
- family_pilot_report.py: same separation; no lazy window/status/ledger install.
- family_pilot_window.py: phase removes ONLY bootstrap(cur); calculation intact.
  Administrative configure/bootstrap still exist unchanged.

Runtime metadata guard verifies actual relations resolved by the same unqualified
names used for DML, not hardcoded public.*. SELECT LIMIT 0 locks those relations
for the current transaction without reading participant rows. It checks ordinary
relations, exact TEXT/NOT NULL/non-generated columns, validated nondeferrable
PK/UNIQUE/FK, usable immediate unique indexes, exact ordered key columns and FK
target/action, and the PG16 canonical receipt-state CHECK. Extra columns or
constraints are deliberately fail-closed pending review. It emits one generic
error without table contents/DSN/provider IDs. It never repairs or commits.

PostgreSQL primary documentation used:
https://www.postgresql.org/docs/16/catalog-pg-constraint.html
https://www.postgresql.org/docs/16/catalog-pg-attribute.html

The catalog query/canonical CHECK representation has NOT been executed against
PostgreSQL here. Real PG/ACL validation is still required before deployment.
Metadata mocks and SQLite receipt tests are not that evidence. This is not a
claim of safety against privileged migration after the send claim commits.
Existing uncertain HTTP/receipt persistence still forbids automatic resend.

## Explicit administrative migration procedure (NOT executed)
1. Stop/disable the relevant pilot sending/ingress through separately authorized
   operations; choose the existing isolated lab database and trusted search_path.
2. Confirm contact enrollment schema already exists (separately administered).
   No contacts/consent/windows/messages are created by this migration.
3. Through an authorized private administrative connection and explicit
   transaction call:
   `install_pilot_runtime_schema(cur, confirmation='INSTALL_FICTIONAL_PILOT_RUNTIME_SCHEMA')`
4. This installs, in order, sessions, bookings, events, legacy meta statuses,
   window, audit, reply refs (FK to events), reply receipts; then verifies ledger.
   Caller commits ONLY on success, otherwise rolls back everything. No GRANT,
   CREATE ROLE, application DML, network or retry is performed by the helper.
5. Existing incompatible objects are NOT silently modified by IF NOT EXISTS.
   Verification failure requires a reviewed administrator migration, not runtime
   ownership, CREATE privilege expansion, dropping records or bypass flags.
6. Runtime continues using existing needed SELECT/INSERT/UPDATE privileges and
   catalog reads, not table ownership/CREATE. Validate using actual least-privilege
   PG role in the disposable laboratory before any rollout.

No migration command is imported/executed by sender, status/message ingress,
report, phase or host startup. No persistent credentials were generated/read.

## Verification and limits
New tests use scripted catalog/DBAPI responses with explicit stage assertions;
positive sender verifies claim commits before exactly one fake HTTP; unknown
claim ACK prevents HTTP. Status duplicate records receipt before acknowledgement,
retains no resend; report/phase preinstalled path is read-only. Missing/incompatible
ledger blocks sender/ingress/report before any provider attempt or application
DML. Migration test requires explicit confirmation and all eight DDL objects.

The inherited SQLite host receipt fixture now provisions the COMPLETE schema in
setup, not implicitly during operations. Catalog rows are an explicit fixture;
preceding LIMIT 0 still touches the actual SQLite tables. It preserves existing
receipt-before-response, signature, dedup and uncertain-ACK assertions.
The full-startup test pins the NEW hashes for changed family_pilot_pg/send_once;
other five pins remain unchanged, and no fallback is used with this full tree.

Focused command from nexus_integrado:
PYTHONPATH=.:tests ../../operator_session_pr63/.venv/bin/python -m unittest test_family_receipts_schema_gate test_family_pilot_receipts test_morpheus_receipt_transactions test_family_pilot_pg -q

No real SQL/role change, PostgreSQL execution, WhatsApp/Google/Render operation,
publication, deploy, CI or new cost. Other DDL remains elsewhere by design,
including administrative contact/window setup and existing startup smoke tools.
This patch is NOT a global repository DML-only or safe-redeploy certification.
