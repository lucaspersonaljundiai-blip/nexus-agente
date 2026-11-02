# Separate runtime PostgreSQL episode addon — PREPARED, NOT EXECUTED

Four new files only; no modification of the previously delivered 17-file episode package. Requires that exact patch (`ef8b5d82d0f2bb3ce6dfdaacb6494ff004f0db10ca4c2d028d01fc9cd2b7fdcd`) on repository HEAD d112e309. This is not a replacement booking engine or another schema migration.

## Intended acceptance boundary

The existing disposable `test_activation_acl_pg`/`manual_cancel_pg16` harness resets the lab and seeds the predecessor CREATE. Its existing cancellation worker runs with fake HTTP. The successor is **never** inserted by fixture SQL: the helper performs questionnaire, offer, selection, post-selection refresh and final confirmation through the existing composition.

Real code under test includes `FamilyCalendarProviderPG` (persisted refresh, options, bound checks, revalidation), `PilotSharedCreateAuthorityPG` (configuration-to-template validation, source, predecessor admission, projection and prepare), signed-envelope inspection, pilot ingest, and `FamilyCalendarWritePG.prepare_in_transaction`. Configuration-repository authentication/operator scope and the Google READ response are explicit doubles. Existing fixture contacts and predecessor evidence are seeded. No successor provider CREATE is executed; success here means a held source, confirmed origin and staged journal in the same real PostgreSQL transaction—not a completed remote booking or E2E.

## Five prepared cases

1. Applied predecessor cancellation → real successor confirmation/origin/journal; immutable history and replay of new/old confirmation.
2. Two confirmations for one patient: real transactions, one winner, observed `pg_blocking_pids` before commit.
3. Two patients with different overlapping slot aliases: same common-lock observation, one winner despite distinct slot IDs.
4. Existing late cancellation-finalization failure leaves unresolved predecessor; restart and successor creation remain blocked.
5. Lost commit acknowledgment after real ingest commit: replay retains the same source/operation and creates no second episode.

The race observer calls the real `prepare_in_transaction` before waiting; it is instrumentation, not a substitute. Assertions on winners, source counts, origin/journal states, sessions/events and historical bytes execute outside worker exception handling. Arbitrary rival errors/timeouts are not accepted as successful exclusion.

## Guards and limits

- Default test discovery **skips all five**. Existing explicit disposable ACK, fixed loopback DSN/database/users and exact PostgreSQL **16.15** validation remain required. PG17 is not accepted.
- Source hashes are checked before importing connection/reset-capable harness modules. Runtime module paths are checked to reject cached/import-shadowed older source trees.
- No new server, CI, grants, credential discovery, migration permission or live action is introduced. Existing destructive lab reset is invoked only after identity/version/hash checks in a future separately authorized run.
- The fixture uses the privileged existing lab connection; it does not certify production runtime ACL/RLS permissions on new columns. Configuration authority and READ are doubles; WSGI hosting and actual Google/Meta transport are excluded.
- Local validation covers syntax, no-I/O construction/API smoke, 102 exact source hashes (including all locally imported harness/runtime modules), missing-ACK and tamper rejection, patch application and five skipped cases. **Zero PG cases executed**; no claim of real concurrency/SQL acceptance yet. PostgreSQL16.15 remains unavailable.

This addon does not require the separate release-regression three-file patch. Its manifest reuses canonical pinned harness/source identities, overriding only the explicit 17-file episode changes and hashing these two new executable test files. It adds no overlapping edits to those earlier packages.
