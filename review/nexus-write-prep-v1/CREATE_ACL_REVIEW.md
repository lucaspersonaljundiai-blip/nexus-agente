# CREATE runtime ACL review — not remotely applied

Candidate: `05_create_runtime_acl_REVIEW_ONLY.sql`, ROLLBACK default. No ownership, memberships, sequences, grant option, DELETE/TRUNCATE, DDL or policy mutation. Additive GRANTs require independent effective-privilege audit; they cannot revoke inherited authority.

## Scope matched to source
- `family_pilot_pg`: reads existing contacts, UPDATE consent_confirmed only for authenticated ACEITO/PARAR; sessions read/insert/update; bookings insert, source events/audit/status insert. No contact registration/role/digest replacement, no window modification.
- `family_calendar_provider_pg`: immutable configuration/evidence/selection/revalidation INSERT+SELECT, no rewrite or deletion.
- `family_calendar_write_pg`: immutable initial journal INSERT, transition columns UPDATE, source confirmation row locks, final reply queue update.
- `pilot_shared_create_authority_pg`: trinity initial columns INSERT, SELECT/CAS state+event_id+updated_at only; no release JSON or occupancy lifecycle mutation.
- `pilot_occupancy_projection_v3`: Morpheus sources SELECT only. `family_supervised_host` mounts initial Morpheus booking writer ONLY when changes enabled, therefore CREATE-only ACL deliberately grants no Morpheus mutation.
- `family_pilot_send_once`/receipts: event read/state update, receipt correlation INSERT+SELECT. Test recipient/Meta identifier checks remain mandatory.
- operator scope and approved configuration: SELECT only; no approval endpoint grants.
- WRITE policy SELECT and vault SELECT encrypted payload for actual CREATE. This is materially broader secret custody than enrollment-only and requires explicit authorization. Refresh tokens share encrypted payload although access snapshot only returns access token.

## Locking without mutable booking authority
PostgreSQL row locks require some UPDATE privilege. `UPDATE(confirmation_event_digest)` permits FOR UPDATE while immutable trigger rejects any distinct digest, including NULL transitions. No UPDATE(created_at) or UPDATE table. Local PG18 immutable test passed row locking, no-op and blocked actual digest/timestamp changes, DELETE/TRUNCATE/trigger disabling. Trigger integrity/owner separation are prerequisites, not optional.

## Exclusions / deployment gates
Existing READ/session/principal grants remain prerequisites and are NOT provisioned here. Enrollment ACL is separate. Clean candidate-role PG tests do not prove existing deployment role has no broader inherited permissions. Verify all memberships, defaults, owner identity, public schema CREATE, trigger alteration capability and effective column/table privileges.

Column ACL applies across rows, not tenants. No RLS is invented by this candidate. Confirm dedicated test database and inspect current policies/contents before application; application binding guards are not equivalent to database row isolation.

## Evidence bounds
39 WRITE +28 CREATE +13 shared-authority tests pass; real PG18 tests cover targeted schema/ACL/locking/concurrency/invariants. Candidate 05 must pass its own fresh-role positive and negative tests. Full live supervisor, Google consent/events, Meta delivery and human participant confirmation are NOT established by these local tests.

## Follow-up: window row-lock privilege
Exact query EXPLAIN under candidate 05 found two denied FOR SHARE reads of nexus_family_pilot_window. Do NOT solve with UPDATE on opens_at/closes_at or a table-wide UPDATE.

Candidate 06_window_immutable_lock_REVIEW_ONLY.sql adds a non-SECURITY-DEFINER BEFORE UPDATE trigger rejecting changed created_at, then grants UPDATE(created_at) atomically. Existing family_pilot_window.configure omits created_at; revise updates only opening/closing/duration/run ID, so preserves this metadata. This is NEW hardening, not unmodified LIVE source. Needs separate source pin/review and PG positive+negative verification before inclusion. Runtime must not own relation/function or be able to disable triggers. Existing administrative timing policy is unchanged; runtime gains locking, not window-setting authority.

## PG18 follow-up verified
Reviewed pg18-acl5.log and pg18-window-lock.log: candidate 05 journal/core occupancy passed as clean non-owner runtime; after 06, actual _offer_matches_current_window and both FOR SHARE queries pass, as do 17 exact query EXPLAIN checks. Changed created_at rejected by trigger; timing edits, window INSERT/DELETE/TRUNCATE/disable trigger denied by ACL; owner may revise timing while preserving created_at. Policy/scope/config writes, vault delete, Morpheus update and public table CREATE denied. Thus prior 05 window-lock blocker is resolved locally by 06. This does NOT assert full supervisor or external Google/Meta integration passed.
