# ChangeStore operation evidence candidate

24 October 2026. Increment from d61e259; supersedes that checkpoint's next-step
note only. Candidate remains unwired and cannot claim, commit or notify.

## Concrete change

Analista AT015 (PR87/6383731549) correctly identified that the existing operations
table has no positive-interval CHECK; the legacy CHECK belongs to bookings.
Added `ends>starts` explicitly to the SQL SPEC's reschedule arm. Verified against
the actual d61e259 source that this is the only SQL edit. The new textual test
fails against the old predicate and passes against the corrected one. This is
NOT a PostgreSQL execution or validation of the migration.

`morpheus_change_evidence.py` provides frozen source/target values and a fresh
parameter mapping containing the 19 additive operations columns plus existing
operation/starts/ends. Cancellation carries the original interval and six NULL
target fields. Rescheduling requires a complete target. Both retain source
revision/digest and confirmation/fingerprint links. All opaque hashes remain
unchanged: no unilateral occupancy digest algorithm or new golden hash protocol.

Validation rejects naive/non-datetime inputs, nonpositive or over-24-hour
intervals, invalid buffers (including booleans), overflowing buffered datetimes,
non-ASCII/whitespace labels, malformed digests and exhausted BIGINT revisions.
Instants normalize to UTC before interval comparison, preserving microseconds
and handling DST folds by elapsed time. Error messages do not echo inputs.
The mapping is a serialization boundary, not a database writer. It does NOT
validate scope/booking/event/etag or authenticate the origin of the evidence.

## Executed checks

Python 3.12.14, local offline:

```
cd nexus_integrado
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -p test_morpheus_change_evidence.py -v
```

13 tests PASS, zero failures/errors/skips. Twelve exercise the actual pure
Python mapper/validator; one is a textual SQL guard. Coverage includes exact
22-column mapping, cancellation, missing source/target, interval boundaries,
UTC/DST/microseconds, buffers, revisions, label/digest validation and fresh
mapping/frozen values. A deliberate fabricated-but-coherent fixture passes
shape validation and exposes neither durable nor may_notify flags.

No PG, SQL engine/parser, network provider or concurrency proof was exercised.
These counts do not extend the E2E acceptance matrix. Source/target column names
were compared with the pinned Skynet origin-release hook493496a. Existing
ChangeStore V1 and all Skynet/Trinity files remain unchanged.

## Required next composition

Use trusted evidence obtained and compared inside the transaction, binding exact
scope/intent, active source revision/event/etag and specific booking-operation
authorization. Contact or same WhatsApp alone is not that authority (Trinity
PR87/6384025405). Acquire the shared clinic/professional lock before row locks;
read fresh shared occupancy (Skynet b54019a) and retain unknown holds. Persist
all fields with the booking/operation, then finalize event+booking+origin release
(hook493496a) atomically and independently read back after COMMIT. Lost ACK
remains unknown; no blind provider retry or success notification.

Runtime claim/finish, authenticated policy/confirmation producer, initial
booking adoption and real PostgreSQL tests remain pending. Do not deploy this
SQL alone or mix V1 writers with V2 rows. No migration, provider, CI, merge,
deploy, credential/environment or permission change occurred. Fresh observation:
lab HEAD c2d1646; live dep-dbdvrjss728c738mttm0 at the same SHA. Service live
status does not establish Meta/Google health or authorization.
