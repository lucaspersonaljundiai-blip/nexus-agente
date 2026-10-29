# Pilot occupancy v3: offline proposal only

`pilot_occupancy_evidence_v3.py` defines domain-separated SHA-256 digests over
UTF-8 JSON `[domain,3,object]`, sorted keys, no insignificant whitespace,
ASCII escaping. Datetimes are UTC with six fractional digits and `+00:00`.
Fields, limits, golden vectors and overlap examples are in the source and test.
Snapshot fingerprints sort the occupancy digests and reject repeated identical
entries. Origin and distinct destination may both be included for an uncertain
move. No digest authenticates a record, grants access or reserves a slot.

This version MUST NOT be written into current v2 columns as though it were v2.
`google_shared_occupancy_projection.py` explicitly accepts `occupancy_version=2`
and drops calendar/unit/service and digest when returning `OccupancyHold`;
`morpheus_change_evidence.py` labels its evidence v2 and validates opaque
hashes without recomputation. Consequently a v3 read/claim adapter requires
an explicitly versioned persisted evidence contract in every participating
writer and source, a projection returning the full authenticated v3 evidence,
and coordinated support for the CREATE origin, ChangeStore and family claims.
Missing/unknown version MUST fail closed; historical rows require explicit
reconciliation, never automatic rehash/backfill.

Under PostgreSQL READ COMMITTED the transaction must acquire the existing
clinic/professional advisory lock BEFORE row locks, read every source after the
lock, verify v3 and protected binding, compare fresh evidence, and persist the
claim before releasing the lock. All writers must participate. No external IO
within this transaction. Uncertain provider results retain both relevant holds
until independently reconciled; uncertain commit is not a retry authorization.
No SQLite test proves PostgreSQL isolation or locks. This patch implements only
canonical evidence and synthetic vectors; it supplies no common owner, SQL
migration, write privileges, trusted producer or runnable bootstrap integration.
