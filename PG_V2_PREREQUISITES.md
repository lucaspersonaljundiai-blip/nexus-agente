# NXW2 waitlist booking — PostgreSQL validation prerequisites

Status: static assessment only, 2026-11-02. **No new PostgreSQL cases have been prepared or executed for NXW2.** Existing episode cases cover ordinary confirmation, not the new waitlist route. No E2E, provider CREATE, CI, deployment, grants or live service is authorized or established here.

## Reuse and preserve

Use `tools/twohour_pg_validation/episode_runtime_fixture.py` and its existing `test_booking_episode_runtime_pg.py` boundaries: exact disposable `nexus_test`, approved fixture identities, PostgreSQL **16.15**, explicit `NEXUS_ALLOW_DISPOSABLE_PG=fictitious-local-service-only`, real signed ingest/provider/shared owner/journal SQL, and READ/authenticated configuration doubles only. Do not use PostgreSQL17 as a replacement. Do not launch a server or CI as part of this work.

Keep `booking_episode_runtime_pg_manifest.json` unchanged: NXW2 runtime changes intentionally make its old hashes fail. Before future execution, prepare and independently review a **separate NXW2 manifest** pinning all changed runtime, fixture and SQL bytes and verifying them before connection-capable imports. Do not silently recompute old expected hashes, bypass hash checks or use the previous manifest's success as evidence for NXW2.

The existing `waitlist_bridge_fixture.py` is not directly suitable for successor admission: it uses clinic `nexus-piloto` rather than `clinic`, synthetic provider options and `scope.check=lambda ...: True`. Its copied fixture hashes and AST transformations are intentional historical pins, not permission to change them. Reuse its receipt/bridge test concepts without importing its weakened scheduling authority into the episode fixture.

## Required fixture composition

1. Restore the existing canonical SQL and ACL fixture dependencies into the reviewed tree. Install only in the guarded disposable fixture the existing episode migration plus existing waitlist preparation, audit-outcome, handoff and confirmation-dispatch review SQL. These waitlist scripts use psql variables; retain their existing review renderer rather than assuming raw `connection.execute` suffices. Explicit fixture-only replacement of final ROLLBACK with COMMIT must remain behind exact target/version/ack guards.
2. Compose real `FamilyWaitlistPG` with the real episode fixture provider. Supply an explicit test double for the existing current-READ authorization boundary; do not replace `provider.check`, owner admission, projection or journal.
3. Align the fixture's approved offered slot with the predecessor's cancellation vacancy: current episode fixture slots start at now+4h, whereas the seeded predecessor is now+2h. A mismatch is not a valid waitlist vacancy. Preserve the professional/calendar/unit/service and interval/buffer semantics.
4. Install `waitlist.record_release` into the existing cancellation adapter **before** the real fake-HTTP cancellation executes. Seed only the historical predecessor CREATE; obtain vacancy from the actual terminal cancellation path, never an invented release boolean or direct successor inserts.
5. Use authenticated ingest for explicit queue enrollment and questionnaire completion. The handoff requires session stage `slots`, a complete allowed questionnaire, no selected slot, and no live ordinary offer. Establish this state deliberately without mutating historical confirmation/provenance bytes. Session/preparation/configuration fingerprints must match.
6. Use real ledger preparation and handoff `tick`, with `booking_enabled`/episode controls explicitly enabled only in this fixture. Preserve production defaults OFF. The persisted original envelope stays root version1 with protocol `handoff_version=2`, purpose `booking_confirmation`.
7. Supply actual fixture fence/admission scope required by `FamilyWaitlistConfirmationBridge`. `RuntimeEpisodeCase.raw` currently omits provider timestamp; NXW2 bridge input requires a properly bounded authenticated timestamp. Add it to the dedicated NXW2 fixture input, not a bypass of bridge validation.
8. Either explicitly seed the historical first-offer delivery (and label that limitation), or reuse the existing first-offer adapter with fake HTTP. For the second prompt, exercise actual signed selection -> dispatch ledger -> fake sender response -> signed delivered/read receipt. Do not pass caller `delivered=True` or manufacture a claim that a real external recipient received anything.
9. Persist a genuinely later READ, then invoke the real signed NXW2 `Confirmar reserva` event. Exercise `_stage_waitlist_confirmation`, real selection/revalidation SQL, `_claim_confirmed_booking`, owner source/admission and journal staging. Never INSERT the target booking, origin or journal as fixture setup.

## Essential proposed assertions (not yet executable NXW2 cases)

- Cancelled predecessor -> NXW2 explicit confirmation -> exactly one staged target booking/origin/journal, held source event and immutable original handoff/history bytes.
- Legacy NXW1 acceptance remains interest only; no target reservation.
- Missing/wrong/cross-patient second delivery or protocol metadata cannot stage anything.
- Concurrent confirmations or overlapping slot aliases yield one winner under observed PostgreSQL blocking, not a sequential Python-only simulation.
- UNKNOWN predecessor/provider outcomes block successor; replay/lost ACK cannot issue a second CREATE identity.
- Old cancellation/confirmation cannot select or modify the successor.
- Late error after handoff acceptance or journal preparation rolls back handoff, input event, audit, selection, session and reservation together.
- Final metadata fields are immutable copies of the original offer except explicitly advancing READ reference and adding final selection/provenance metadata; oversized nested snapshots reject at the retained 8192 bound.

## Scope and permission limits

This can be a focused extension of the existing fixture, but is not a one-line flag change. No extra product DDL is presently identified for metadata linkage. Existing audit outcome allows `calendar_pending`; write it with the original single INSERT, not a new UPDATE privilege. Production runtime ACL acceptance remains separate: the current episode fixture uses privileged lab SQL and cannot establish effective production grants/RLS. New manifest and fixture work plus PostgreSQL16.15 execution require the next expressly authorized validation continuation. Provider CREATE, actual delivery and operational E2E remain outside this test boundary.
