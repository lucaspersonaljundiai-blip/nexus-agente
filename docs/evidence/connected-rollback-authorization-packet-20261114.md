# Connected test database rehearsal — authorization packet

Status: original rollback-only package authorized and executed once. Original CLI returned NOT_VERIFIED_NO_RETRY due a context-sensitive catalog fingerprint comparison after ROLLBACK. Separate read-only reconciliation confirmed reversal of the migration mutation scope. See connected-rehearsal-rollback-reconciled-20261114.json. No permanent application authorized.

Target is only Render test PostgreSQL dpg-dbqggalbedkc73dhkn30-a, database nexus_whatsapp_inbox_teste, private principal nexus_inbox_teste. The existing FREE private setup service may run the pinned rehearsal client; keep the static service start and restore its original build afterward. No paid resource or pilot activation.

The SQL combines the reviewed private approval structure and current ACL/RLS proposal in one transaction. Its synthetic clinic/run/group constants do not create a real approval. The required result is a final ACL/RLS postimage check, mandatory ROLLBACK and equality of metadata fingerprints. The SQL has no COMMIT path. It requires inactive windows and disabled write policies, and acquires14 existing target locks NOWAIT. Locks may briefly block test traffic after acquisition; transaction time is bounded to30seconds. A busy/changed target aborts without retry.

Command after specific owner authorization, inside the existing private test service with its protected DSN and verified PostgreSQL18 client:

    python -I scripts/rehearse_connected_test_acl_rollback.py --owner-authorized-test-acl-rollback-only

The executor pins SQL SHA256 5ab177b41247c7bae0da26a86e5468bb45a5e121906f97473aa27053675d1c91, service, host, database and principal. It enforces TLS/SCRAM and passes the password only through a temporary0600 passfile. It prints a sanitized result; no raw client output, provider key, DSN, patient row or automatic retry. Missing client18 fails closed.

Expected result: ROLLED_BACK_CATALOG_VERIFIED. Any other outcome is NOT_VERIFIED_NO_RETRY and must not be treated as success. This authorization would not authorize a permanent migration, real custody record, policy activation, Google/Meta request, message, pilot START or production change. Those remain separate later steps.

Fixture evidence:3 real PostgreSQL18.7 cases PASS plus6 execution-boundary unit cases PASS; see docs/evidence/connected-rollback-rehearsal-ready-20261114.json. These tests do not replace the requested connected rehearsal or independent approval for permanent application.

The executor now pins the corrected canonical fingerprint bundle above. This corrected version passed4 local PostgreSQL18.7 cases, including the actual wrapper pg_catalog-only initial search_path. It has NOT been rerun against the connected database; there was only one connected migration rehearsal. The prior original hash is retained in the immutable attempt receipt. Permanent migration remains a separate future action.

A504 offline follow-up: before any table lock the rehearsal rejects windows overlapping the captured next30seconds, then rechecks the same deadline under lock. The corrected rehearsal has not been rerun connected. The new permanent EMPTY-structure proposal is a different, separately owner-authorized action; see empty-private-install-authorization-20261114.md.
