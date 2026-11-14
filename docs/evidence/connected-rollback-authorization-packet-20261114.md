# Connected test database rehearsal — authorization packet

Status: prepared and fixture tested; NOT EXECUTED on connected database.

Target is only Render test PostgreSQL dpg-dbqggalbedkc73dhkn30-a, database nexus_whatsapp_inbox_teste, private principal nexus_inbox_teste. The existing FREE private setup service may run the pinned rehearsal client; keep the static service start and restore its original build afterward. No paid resource or pilot activation.

The SQL combines the reviewed private approval structure and current ACL/RLS proposal in one transaction. Its synthetic clinic/run/group constants do not create a real approval. The required result is a final ACL/RLS postimage check, mandatory ROLLBACK and equality of metadata fingerprints. The SQL has no COMMIT path. It requires inactive windows and disabled write policies, and acquires14 existing target locks NOWAIT. Locks may briefly block test traffic after acquisition; transaction time is bounded to30seconds. A busy/changed target aborts without retry.

Command after specific owner authorization, inside the existing private test service with its protected DSN and verified PostgreSQL18 client:

    python -I scripts/rehearse_connected_test_acl_rollback.py --owner-authorized-test-acl-rollback-only

The executor pins SQL SHA256 7702d98d067942e90d7a5407e99c74375fb24fd3b435b7aae3f14a161d980939, service, host, database and principal. It enforces TLS/SCRAM and passes the password only through a temporary0600 passfile. It prints a sanitized result; no raw client output, provider key, DSN, patient row or automatic retry. Missing client18 fails closed.

Expected result: ROLLED_BACK_CATALOG_VERIFIED. Any other outcome is NOT_VERIFIED_NO_RETRY and must not be treated as success. This authorization would not authorize a permanent migration, real custody record, policy activation, Google/Meta request, message, pilot START or production change. Those remain separate later steps.

Fixture evidence:3 real PostgreSQL18.7 cases PASS plus6 execution-boundary unit cases PASS; see docs/evidence/connected-rollback-rehearsal-ready-20261114.json. These tests do not replace the requested connected rehearsal or independent approval for permanent application.
