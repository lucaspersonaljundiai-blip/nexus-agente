# Two-process synthetic transport rehearsal (#128)

Run from repository root with the existing Python standard library:

```sh
python -B -m tools.skynet_lab.run_sqlite
```

No services, network ports, downloads, secrets, environment configuration or
credentials are needed. Two bounded `spawn` children use separate private Pipes
and bounded JSON messages (not pickle for message payloads). The parent associates
each endpoint with its assigned role. This is OS process/channel ownership under
one trusted local user, not remote authentication, a sandbox, autonomous chats,
an AI model or the real Skynet runtime. Processes share filesystem privileges.

The Analyst child submits the command; the host checks its channel principal
against corrected PR129. One fixed `review_evidence` task is permitted. The
worker receives that command and reviews an immutable fictitious fixture, returning
its digest, IDs and invocation counter. The host validates the response on the
worker-only channel. A new SQLite file in a private TemporaryDirectory is removed
at completion. No arbitrary DB target or handler can be passed to the CLI.

The prototype `lab_binding` table stores canonical complete command content,
message_id, task_id, result and Analyst receipt. Binding plus initial claim commit
atomically before a running WorkerEvent is committed. The unique task_id prevents
using a new message ID to bypass a previous claim. Replay only reads; a conflicting
body for the same ID is rejected. Running/uncertain work is never reinvoked.
`apply_terminal` commits the existing terminal receipt and lab result metadata in
one transaction. Readback uses new connections/transactions. The host reads on
behalf of the worker principal and independently permits delivery to its Analyst
channel. `analyst_ack` is a separate transport receipt; `consumed_by` remains NULL.
Nothing reinterprets SELF-ACK as cross-agent authorization.

This table and initial claim code are **laboratory prototypes**, not additions to
production LINK. The schema is a minimal SQLite adaptation. `PgLedger` and the
existing PR119 test-only `Bridge` are reused unchanged; the bridge translates SQL,
strips FOR UPDATE and uses a synthetic updated_at value. This is NOT evidence of
PostgreSQL SQL syntax, locks, isolation, grants, migrations or production durability.
PR120's terminal/readback/reconciliation approach and corrected PR117 schema are
recorded in `sources.json`; `reference_schema_v2.sql` is the exact PR117 blob,
identical to PR120, for provenance only and is not executed by the SQLite run.
The PR120 PostgreSQL runner itself is not executed. The current environment lacks
psycopg/psycopg2 and native PostgreSQL binaries; nothing was installed.

The runner checks pinned imported source blobs before creating processes, after
Python imports; this is provenance verification, not a secure execution gate.
The worker rechecks command validity immediately before its synthetic effect. It
exercises one happy roundtrip plus wrong sender, wrong recipient, revocation,
exact replay, conflicting message, lost Analyst ACK/readback and an injected
interruption after the synthetic effect before terminal persistence. That last
case remains reconciliation_required on retry; it demonstrates no reinvocation,
not recovery of a missing result or exactly-once effects. Process crash/restart,
parallel competing hosts and unknown COMMIT outcomes are not tested here. Replays
require current authorization and unexpired command validity. A trusted host must
supply current policy; no DTO proves authority. Python assertions must be enabled
(optimized Python is explicitly rejected before creating the laboratory).

Next: LINK review the lab binding/claim/return policy, select its actual admission
API and port the composition to its dedicated PostgreSQL lab when dependencies
are already available. Keep real Skynet/chat integration and external identity
verification as separate acceptance gates. Do not publish/merge/deploy this lab
as production transport.
