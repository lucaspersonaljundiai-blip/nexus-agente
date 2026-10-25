# Isolated LINK/Analyst PostgreSQL composition laboratory

Prepared for #107/#113 after engineering notice #79/6394438047. This is a test
tool, not a deployed coordinator, authenticated agent, model, scheduler or outbox.
No real PostgreSQL result is claimed for this delivery.

## Exact composition

- Runtime/tests: PR119 `df93f112567964ac73bfe451b9cb2f7260dc49f0` (includes PR118/116/114/111).
- Corrected new-database schema: PR117 `ea3d4e86e68ae45185c21a73a7f56adc475a7801`, copied unchanged into this test directory.
- Claim/recovery statements: PR108 `3765b11a8e945ec04b1d2a6a10da79b9de94d048`, copied unchanged here.
- Additive result/consumption columns: original PR119 SQL specifications.
- `sources.json` pins 21 blobs. The preflight hashes actual bytes, including fixture copies, before any connection.

Do NOT initialize this composition using `claim_sql.SCHEMA_SQL`: that older
definition omits `last_timestamp` and excludes terminal states from preserved
lease identity. The test uses PR117 schema then the two additive SQL files.
This is fresh-schema composition, not an existing-database migration. No source
under `link/` or `analyst/` is changed by this delivery. PR115 queue-ID correction
is not included or validated here; queue discovery/selection is outside this PG probe.

## Run

Preparation only, no database access:

```bash
python3 tools/link_lab/run_pg.py
python3 -m unittest discover -s tools/link_lab -p test_preflight.py -v
```

For a machine with LOCAL Docker (`/var/run/docker.sock`) and Python with psycopg 3:

```bash
bash tools/link_lab/run_docker.sh
```

If needed, install `psycopg[binary]` in a disposable virtual environment and set
`NEXUS_LAB_PYTHON` to its Python path. The runner does not install Python packages.
It pulls the official `postgres:16` image if absent, prints its ID/digests, then
starts that exact image with network disabled, no published ports, bounded
resources and temporary data in tmpfs. It uses a random database name/password,
Unix socket inside a private temporary parent directory, and rejects host auth.
The container/data/socket directory are removed on normal exit or error. SIGKILL
or host loss cannot guarantee trap execution: inspect the printed lab container
name and remove only that container if interrupted. The downloaded Docker image
remains cached; no Render resource or pilot database is touched.

The harness also accepts explicit `--run-isolated --socket ABSOLUTE_DIRECTORY
--database nexus_link_lab_16HEXCHARS`. Only use this with an expendable LOCAL
PostgreSQL 16 instance. It rejects non-socket targets and ordinary database names,
clears inherited libpq PG* settings, checks the server/database, and creates and
drops only its own UUID-named test schemas. These guards are not a sandbox against
a malicious local socket or privileged operator. The database account is the lab
superuser: this does NOT test production ACLs or external authentication.

Seven real-PG cases are prepared: committed result/read/self-ACK/replay;
overlapping two-connection claims; terminal rollback; lost commit acknowledgment;
wrong digest/identity/scope; recovered generation fencing; missing result schema.
Faults are injected around actual psycopg transactions without translating SQL.
Two overlapping SQL connections do not represent three real workers or AI agents.

## Evidence from this Work environment — 25 October 2026

21 original blobs reconstructed and verified against Git blob SHA-1.
64 original offline cases passed in Python 3.12: 58 on the initial module-based
invocation; two other modules initially failed import because `link/` was absent
from PYTHONPATH, then their six cases passed with `PYTHONPATH=.:link`.
The 64 is the unique passing-case count; import errors are not added as cases.
These original tests use synthetic data/SQLite and do not establish PostgreSQL behavior.

Four new preflight cases passed. The positive AF_UNIX check initially raised
PermissionError because this runtime prohibits sockets; it is now explicitly
skipped under that exact capability limitation, not counted as a pass.
Python compilation and shell syntax checks passed. The Docker runner stopped
with exit 2 and `BLOCKED: Docker unavailable`; zero PostgreSQL cases executed.
Package-manager setup also failed on unavailable UID/group operations; no server
was installed, no database was started, and no pilot credential was accessed.

Still required: execute these seven cases on the local Docker lab, review the
results, then separately validate auth/least-privilege ACLs, recovery history,
automatic delivery and real agent execution. No merge/deploy or E2E readiness
follows from this preparation. No workflow was changed or manually dispatched.
