# Prepared real-binding test ACL application

## Current status: applied and verified

The owner explicitly authorized the exact persistent test ACL application and restoration. At `2026-11-14T15:32:59.380801466Z`, deploy `dep-dbs7u83l550s73fnj8ug` emitted **REAL_TEST_ACL_COMMITTED_VERIFIED**. The locked protected binding matched the real plan fingerprint; all14 relation catalog postimages matched in a new READ ONLY transaction after the sole COMMIT, and10 reviewed RLS tables were verified. The earlier approval-review block below is historical and superseded by this explicit authorization and completed execution.

The original inert setup service was restored: `dep-dbs7v2t6e07s7393onsg`, original b3c20085 commit, LIVE at `2026-11-14T15:35:17.683777Z`. Original build/start, FREE plan and auto-deploy OFF preserved. No provider, token renewal, custody approval or pilot activation occurred. Operational freshness/readiness remain false. Receipt: `docs/evidence/real-test-acl-applied-20261114.json`.

## Historical preparation

## Decision and current status

The owner requested immediate focused work toward the next complete test after being shown the remaining ACL, OAuth, configuration and operational validation work. The real-binding ACL executor has now been implemented and validated locally. Automatic approval review nevertheless rejected saving its build command because it judged the explicit permission on record to cover only the preceding read-only inspection. No connected ACL execution or new deployment occurred; no alternate execution route was attempted.

The exact pending action is **one persistent ACL/RLS migration on the existing private test database**, then restoration of the private setup service. This grants the reviewed runtime permissions on 14 relations and clinic/run/group isolation policies on 10 tables. It does not authorize production, create custody approvals, renew OAuth, enable WRITE flags, populate service scope, open a test window, or start/send the pilot.

- Database: `nexus_whatsapp_inbox_teste` (PG18), private owner `nexus_inbox_teste`.
- Runtime role: `nexus_pilot_runtime_v1`; it must remain nonowner/non-superuser/non-BYPASSRLS.
- Existing FREE setup service: `srv-dbqjc0ec6qcc73fh2mag`, auto-deploy OFF.
- Reviewed immutable SQL: `tools/twohour_pg_validation/activation/CURRENT_TARGET_ACL_RLS_REVIEW_ONLY.sql`, SHA256 `07ce1c89048279a31fceb07f31416e6faa3a58ff5615bdab4e476b9586f9758c`.
- Executor: `scripts/apply_real_test_runtime_acl.py`, SHA256 `0c4a7f5d3d41ceec8fbe5f32a07f1d00993a6277d1944cae2a5884932b2383de`.
- Execution/test commit: `ac509f452690de37ce8943dd5834eb3c7e931251`.
- Temporary command: `pip install -r nexus_integrado/requirements-hosted-demo.txt && python -I scripts/apply_real_test_runtime_acl.py --owner-authorized-real-test-acl`.
- Preserve the existing inert static start command; restore the original build command and inert commit `b3c20085f03650fae2c16f3021f2c04783367196` after execution.

## Transaction guarantees

The executor validates the fixed service/host/database/private owner and TLS/SCRAM configuration. It rederives the protected READ group, validates the current encrypted principal, READ/WRITE credentials and policy identity bindings, absent enrollment locks, unused proposed run, empty private approvals and disabled WRITE action flags inside the transaction.

The comparison pin is the previously verified proposal fingerprint `e854966d13faf0ae06044c640589e4093a637c2c373a991753f97221dadf4bbe`. The raw group/account/calendar remain private. An expired OAuth token/policy does not prevent installing inert ACL, and cannot authorize an operational request: outputs explicitly separate `proposal_binding_integrity_verified`, `operational_freshness_verified` and `operational_ready=false` (A505).

Before exclusive locks, reject any window overlapping a captured 30-second horizon. Acquire protected-source SHARE and target ACCESS EXCLUSIVE locks with NOWAIT; recheck the same window horizon after locks. A 30-second transaction timeout and shorter statement/lock timeouts bound the transaction (A504). All original reviewed SQL guards remain; only the limited, exact psql guard grammar is compiled to Python boolean checks. A false final catalog guard raises before the sole COMMIT (A503).

The exact effective grants, policy expressions, ownership and RLS metadata on all 14 targets are captured before COMMIT and compared in a new READ ONLY transaction afterward. The verifier separately confirms private approvals still empty and all four WRITE action flags still disabled. A failed/uncertain COMMIT or post-COMMIT verifier failure reports `STATE_UNCONFIRMED_DO_NOT_RETRY`; never retry automatically.

## Validation actually executed

Native PostgreSQL **18.7 (180007)**, fresh fictitious local cluster, stopped/removed afterward: **8 tests passed; 0 failures, errors or skips**.

1. COMMIT plus matching catalog in a new READ ONLY transaction.
2. Wrong fingerprint refuses and preserves original catalog.
3. Late final-guard failure rolls back every grant/policy mutation.
4. Imminent window refuses before taking exclusive locks, even with another reader.
5. Existing private approval refuses without replacing it.
6. Expired policy cannot produce operational readiness.
7. Cross-clinic SELECT and INSERT RETURNING isolation after COMMIT.
8. A post-COMMIT scoped-policy mutation is detected by a new catalog snapshot.

Additional unit boundary checks: **6 passed**, covering no flag, wrong service/database, uncertain COMMIT, post-COMMIT drift, redacted errors and forbidden SQL following the final guard.

Initial local fixture attempts exposed only fixture reset/duration issues; these were corrected before the final 8/8 run. No connected database was used in those tests. The preexisting reviewed ACL acceptance suite is unchanged.

## Independent preparation while the ACL action is blocked

`scripts/draft_next_pilot_configuration.py` is a pure serializer preview: proposed test service, 15-minute duration, eight candidate slots in a two-hour span, timezone America/Sao_Paulo and test-only restrictions. It uses the actual `ServiceConfigContent` and scheduling serializers; it does not touch DB, environment credentials, Google, Meta or a schedule. An explicitly supplied timezone-aware preview instant is required. Actual configuration revision, digest, source and custody are deliberately unresolved; no approval is fabricated.

The draft keeps `requires_human_approval=true`, which `rules.py` treats as **no automatic offer until team release**. This does not prove the separate professional-acceptance-before-patient-confirmation workflow. That operational path remains an explicit validation item. The preview check used a fictitious 2030 timestamp, never an actual test appointment.

Read-only infrastructure inventory confirms `nexus-agenda-login-teste` already runs the mobile Google auth backend, while `nexus-whatsapp-entrada-teste` is inbound-only. Neither was modified or restarted. Paid/suspended services were not resumed. OAuth renewal must use the existing protected auth boundary; no keys will be moved into an unrelated service or exposed.

## Preserved connected state

Render API confirms the original setup build command, inert start, FREE plan and auto-deploy OFF. Last deployment remains `dep-dbs77aqfngtc73bts9rg`, original inert commit, LIVE since `2026-11-14T14:44:34.573849Z`. Saving the attempted ACL command was rejected before it changed the field; the open edit was cancelled. No ACL grants, provider calls, token refresh, service/scope rows, custody approvals or pilot START were executed in this work round.
