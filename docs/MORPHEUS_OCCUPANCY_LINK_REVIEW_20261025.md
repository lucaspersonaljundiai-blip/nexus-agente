# CREATE / ChangeStore source-link boundary review

25/10/2026. Source pinned to Skynet b54019a4175a41371063943ce15b79494aa56035.
This is an independent review branch, not a replacement for Skynet's newer work.

The initial suspicion about different CREATE and booking occupancy digests was
DISMISSED after reading the actual hook contract. It explicitly forbids equating
these domains before a shared canonical producer is agreed. The original fixture
intentionally uses CREATE c*64 and booking d*64. No defect or security bypass is
claimed from that difference; no production-source patch is proposed.

Five new regression tests exercise the actual shared projection with its original
scripted DBAPI fixtures: distinct digest domains accepted; changed initial raw
interval rejected; changed buffer-policy digest rejected; pending source must
match the BOOKING-domain digest; modified pending raw buffer rejected despite
unchanged matching source hash. No stub replacement of the projection/hook logic.

Executed final command (Python3.12.14):

```
cd nexus_integrado
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:tests:../fixture python -m unittest test_google_shared_occupancy_projection test_morpheus_occupancy_source_links.SourceLinkTests -v
```

18/18 PASS, zero errors/failures/skips: 13 original projection tests and 5 new
source-link regressions. Original fixtures prohibit network. DBAPI is scripted:
this does NOT prove SQL, PostgreSQL transactions, ACL, locks, concurrent writers,
real providers or end-to-end delivery. No shared digest is minted here. The
separate-domain hash itself is not authenticated by this test or the DTO.

Local composition manifest records exact Git blob hashes. Repo source modules
were checked against the pinned tree; three initially older local dependencies
were replaced by the exact pinned source before the final execution. External
PR64/65 fixture modules retained from the earlier test composition are listed by
hash separately; not claimed to reside in this source tree. No full upstream
suite outside the named tests was rerun.

Integration consequence: ChangeStore must preserve its source digest AND the
protected raw source snapshot while retaining the separate canonical CREATE
origin reference. Do not introduce a CREATE-digest==booking-digest guard as a
purported fix. Shared claim/finalization remains pending; this review does not
implement it or unlock production writes.

HEAD lab c2d1646 and Render live d7a1211/dep-dbeigrjncjis73ec1d1g rechecked.
No runtime, HMAC, database, migration, credentials, grants, provider, deployment,
message, CI dispatch or cost changed. Engenheiro/Skynet notified before review;
results handed off without asserting their acknowledgment or approval.
