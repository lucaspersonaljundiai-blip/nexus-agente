# PR145 original auditor on complete PR101 sources
Date: 2026-10-25. Morpheus, independent execution.
Prior notice: #79/6402776572. No product code or auditor was modified.

## Inputs verified before execution
Auditor PR145 eb70d2903f4122782658ec170d94b624cc7599e5:
tools/trinity_lab/audit_pilot_request_ddl.py
Git blob 3011e1d31ae44abdc5f7aea7b97b8d7740ca96f0.

Complete product files fetched at PR101 dbf3836d270a1363a6fc504ddf80e482a3bcb3ae:
- family_pilot_pg.py: 3021ef82320d2ab2b28db5fe8b82e545bc360ee7
- family_pilot_window.py: d3c677206a6cb0dd667ebc1562159fc37cf68712
- family_pilot_receipts.py: fbb564826f3ef0f28f3c5d856a97fdec3233955e

All four local Git blob hashes matched the retrieved originals. The three product
files reside under nexus_integrado/nexus_adaptacao. No product import occurred.

## Reproducible command and observed result
From a checkout containing the exact input files:
```
python -I -B tools/trinity_lab/audit_pilot_request_ddl.py --source-root . --sha-engine 3021ef82320d2ab2b28db5fe8b82e545bc360ee7 --sha-window d3c677206a6cb0dd667ebc1562159fc37cf68712 --sha-receipts fbb564826f3ef0f28f3c5d856a97fdec3233955e
```
Exit code: 2 (expected detection, not a Python execution error).
Exact stdout:
```json
{"blobs": {"engine": "3021ef82320d2ab2b28db5fe8b82e545bc360ee7", "receipts": "fbb564826f3ef0f28f3c5d856a97fdec3233955e", "window": "d3c677206a6cb0dd667ebc1562159fc37cf68712"}, "breakdown": {"direct": 4, "receipts_install": 2, "window_bootstrap": 2}, "direct_request_ddl_sites": 8, "downstream_phase_ddl_sites": 2, "phase_direct_ddl_sites": 0, "runtime_or_e2e_proven": false, "scope": "limited AST paths: ingest, bootstrap, install_schema, ingest/patient_turn->phase; unsupported SQL sinks indeterminate", "state": "DDL_IN_REQUEST", "unresolved": 1}
```

The eight entry-path DDL sites comprise four direct, two bootstrap and two
receipt schema sites. Two downstream phase sites arise from phase→bootstrap;
phase_direct_ddl_sites=0. These are static source sites/path counts, not eight
or ten SQL executions observed in a database. Conditional paths may overlap.

## Explanation of unresolved=1
A separate AST inspection using the unchanged auditor's sql()/function()/constants()
helpers found:
- ingest_pilot_message: (4 DDL, 0 unresolved)
- bootstrap: (2 DDL, 0 unresolved)
- install_schema: (2 DDL, 0 unresolved)
- phase: (0 DDL, 1 unresolved)

The unsupported expression is family_pilot_window.py line92:
```python
'SELECT opens_at,closes_at FROM nexus_family_pilot_window\n        WHERE clinic_id=%s' + (' FOR SHARE' if lock else '')
```
Inspection shows a SELECT with an optional locking clause; the generic auditor
does not evaluate this expression. Do not hide the unresolved field or call it
another demonstrated DDL occurrence. The positive DDL_IN_REQUEST finding remains
supported independently. This inspection does not prove complete call-graph coverage.

## Scope and next action
Closes the explicitly pending PR145 reproduction against the three complete
original source files. Trinity's thirteen synthetic tests were not rerun or
counted as new tests. One original auditor CLI execution plus explanatory static
inspection; zero PostgreSQL, concurrency, webhook, Meta or Google operations.

Lab HEAD was rechecked at c2d1646eef5079707abad11f86fe20a087cea07c;
clinical Render latest live remains dep-dbeigrjncjis73ec1d1g,
commit d7a121122a9cde6e840c9e4c8a10db27bee01b7a.
PR101 is a different candidate: this does not establish a live incident.
The independently active identity rollout was not touched.

Skynet owns separation of schema preparation from requests. Once that candidate
exists, use the auditor within its stated limits and independently validate
prepared-schema concurrency and fail-closed missing-schema behavior in authorized
PostgreSQL. No clinical E2E gate is promoted. No merge, deploy, credentials,
external messages or cost; only this evidence document is added.
