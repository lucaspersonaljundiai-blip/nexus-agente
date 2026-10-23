# Booking / Calendar / reply / receipt composition — 23 October 2026

Review-only composition based on PR #65 at
`ed1396edf5c4d421d163b4da83f135f1fffdc305` (itself based on #64/#63).
Branch: `review/morpheus-booking-receipt-composition-20261023`.
Linked to existing PR #65; no duplicate PR, merge, deploy or dispatch.

## Executed result

**65 local tests PASS, zero skips**, Python 3.12: 35 existing Calendar candidate,
19 existing Trinity contracts and 11 new composition cases. Source snapshots
were checked against the exact GitHub blob hashes before execution.

The new tests compose the actual `coordinate_booking`, `PostgresBookingStore`,
`CandidateWriterAdapter`, `CalendarWriteCandidate`, `send_prepared_reply_once`,
accepted-response binding and signed-receipt ingress implementations. Database
operations use a SQLite file shim; Calendar and Meta responses are fixtures.
All network sockets are blocked. The real sender code is invoked with a fake
psycopg module and fake HTTP opener, never a real credential or network request.

The sender's fake HTTP boundary independently reads the database and requires
`attempted` to be committed before accepting the single synthetic send. The
test then persists the returned fixture response and processes a synthetic HMAC
delivery receipt. This connection is test orchestration, not runtime wiring.

Cases:

1. Create → committed booking → single synthetic reply → correlated signed receipt.
2. Duplicate booking cannot create another event or prepare another confirmation.
3. Two bookings contend for one exact slot: one Calendar mutation, one reply.
4. Grant expires during prewrite check: no mutation or confirmation.
5. Explicit confirmation guard denies writing.
6. Lost Calendar response reconciles by reading, without repeating mutation.
7. Unreconciled provider outcome remains unknown and blocks confirmation/retry.
8. Lost claim commit acknowledgement prevents provider access.
9. Finalize commit fails: outcome unknown, no confirmation; claim remains held.
10. Finalize commits but acknowledgement is lost: caller still receives unknown
    and cannot confirm. The stored applied result requires separate recovery policy.
11. Invalid receipt HMAC cannot confirm the bound reply; matching valid fixture can.

```sh
cd nexus_integrado
PYTHONPATH=tests:. python -m unittest test_calendar_write_candidate \
  test_trinity_booking_boundary test_trinity_calendar_adapter \
  test_trinity_pg_booking_store test_morpheus_booking_receipt_composition -q
```

## Source preservation

All existing #65 files, including Trinity and Calendar implementations, remain
byte-identical. The composition adds exact snapshots of these five modules:

| Module | Source commit | Git blob |
|---|---|---|
| family_pilot_receipts.py | bb15a892464f526f40482689a4d7cada1d4ae1e0 | b67869d1489c84053b2e2a3c0e016a7f7c549eed |
| family_pilot_receipt_ingress.py | bb15a892464f526f40482689a4d7cada1d4ae1e0 | ca7fab99a69597ad7ad4be0cc8b25ac2f85c7db7 |
| family_pilot_reply_binding.py | bb15a892464f526f40482689a4d7cada1d4ae1e0 | 8874d62659672121ade54d0b696917d2f139fd8d |
| family_pilot_send_once.py | fbe9a49ff29c1f709c9ee306d1518209ff831e0e | 699cc613dd72415faf8372bcfdd02d472bfebb2a |
| family_pilot_buttons.py | fbe9a49ff29c1f709c9ee306d1518209ff831e0e | b3389231e21be40f8361226c208a542438361317 |

The sender/buttons are absent from #65's base and are added unchanged only to
exercise the existing sender in the composition. No original implementation is
patched. The new composition test and this report are the only authored files.
All three inherited workflows remain manual-only; none was dispatched.

## Exact limits

- SQLite `BEGIN IMMEDIATE` serializes the fixture. Placeholder adaptation and
  removal of `FOR UPDATE OF e` do not reproduce PostgreSQL locking semantics.
  No new PostgreSQL engine or Render integration test ran in this review.
- The fixture has an exact slot key; overlapping intervals with different keys
  are not protected by these tests. There is no general availability proof.
- Grant, consent, participant enrollment and outbound event preparation are
  trusted synthetic fixtures. Incoming patient webhook, real OAuth/login,
  real transport and actual handset delivery are not exercised.
- Only creation is composed through the coordinator. Existing Calendar tests
  cover reschedule/cancel separately; those operations are not demonstrated
  through a durable booking journal by this new suite.
- The inherited OAuth source is #63@3755094; deadline proposal7f26034 and login
  #66 are not incorporated. This is not a deployable or release-ready branch.
- Modules are invoked together by tests only. Runtime still needs reviewed
  transaction/HTTP ACK wiring, recovery, tenant checks and exact-scope grants.

## Next step

Use this composition as the test specification for a real PostgreSQL executor,
including the seven prepared boundary cases from bb15a89. Then compose durable
reschedule/cancel, overlapping-slot protection and actual inbound deduplication
before any separately authorized provider exercise. Existing CI approvals are
not reused automatically and the authorized Render work still requires a usable
private execution path; no firewall, credentials or service was changed.

Fresh environment check: laboratory HEAD
`d74c1ca5799f0d788c6a2b5f5ff10f282f723c85`; Render live deployment
`dep-dbdka3on74is7393g2ag`. This composition is not deployed.
