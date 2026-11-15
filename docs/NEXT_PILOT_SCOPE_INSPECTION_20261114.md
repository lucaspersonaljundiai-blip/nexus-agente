# Protected binding inspection before the real ACL proposal

## Current connected result after explicit owner authorization

The owner answered **Sim** to the exact one-time read-only inspection and restoration request. Inspection ran once at commit `b6361d25413363867b97f77819f1e77a0fd60a94`, deploy `dep-dbs76c61egvs73d1drv0`. At `2026-11-14T14:42:03.953340514Z`, the backend emitted `READ_ONLY_SCOPE_PLAN_INSPECTED`. This supersedes the blocked preparation status below; the earlier rejection remains a historical event, not a current blocker.

The protected active principal, READ credential, WRITE credential and both encrypted policy bindings match the previously approved account/calendar. Both enrollment locks are absent. The proposed run `nia-pilot-20261114-v1` was unused in current windows, history and private approvals at that snapshot; no run was created. The private approval table is still empty and there is no current or imminent window.

Plan fingerprint: `e854966d13faf0ae06044c640589e4093a637c2c373a991753f97221dadf4bbe`.

This fingerprint supports preparing the real ACL proposal. It does **not** approve or apply that proposal. Any executor must derive the protected READ group again, verify the fingerprint and current preconditions, and refuse drift. No raw group/account/calendar value is published.

| Readiness item | Observed result |
| --- | --- |
| READ policy current and enabled | Yes |
| READ access token current | No |
| WRITE policy current | No |
| WRITE access token current | No |
| CREATE / REFRESH / CANCEL / RESCHEDULE flags | All disabled |
| Operator pilot scope rows | None |
| Approved service configuration heads | None |
| Real custody approval | None |
| Permanent agenda ACL/RLS | Not applied in this step |

Expired access tokens do not by themselves invalidate the stored refresh tokens; no refresh or provider request was attempted. Scope/config absence is a separate concrete gap. Professional acceptance and the complete operational flow remain unproven. No pilot was started.

Original build/start restored; original inert commit `b3c20085f03650fae2c16f3021f2c04783367196` is LIVE in deployment `dep-dbs77aqfngtc73bts9rg` as of `2026-11-14T14:44:34.573849Z`. FREE plan and automatic deployment OFF verified by Render API. Connected receipt and restoration: `docs/evidence/next-pilot-scope-plan-connected-20261114.json`.

## Historical preparation packet

The empty private approval structure was committed and verified in the preceding authorized step. This step prepares a read-only verification of the existing approved principal/account/calendar, READ credential, WRITE credential and encrypted policy bindings. It does not apply agenda permissions, create consent, renew tokens, open a window, or start the pilot.

## Exact prepared action

- Existing FREE private setup service: `srv-dbqjc0ec6qcc73fh2mag`.
- Existing test database: `nexus_whatsapp_inbox_teste`.
- Inspector source/test commit: `b6361d25413363867b97f77819f1e77a0fd60a94`.
- Temporary build command: `pip install -r nexus_integrado/requirements-hosted-demo.txt && python -I scripts/inspect_next_pilot_scope_plan.py --inspect-next-pilot-scope-only`.
- Keep the existing inert static start command, service plan and automatic deployment OFF.
- After the single inspection, restore the original build command and the original inert `b3c20085f03650fae2c16f3021f2c04783367196` deployment.

At preparation time, automatic approval review rejected the final submission pending specific owner authorization. No deployment was created by that rejected action, and the original command was restored. The subsequently received authorization and actual execution are recorded above.

## Data handling and verification

The inspector uses only the retained private backend DSN and existing encryption/index keys. It validates the fixed service/host/database/administrator, uses TLS with SCRAM and a bounded READ ONLY / REPEATABLE READ transaction, and ends with ROLLBACK. It never opens storage-repository transactions or calls a provider.

The previously approved binding is extracted as an AST literal from its SHA256-pinned source; the apply-capable older module is never imported. The READ group is derived with the same `_binding(VerifiedAccountBinding(...), index_key)` used by runtime. Both encrypted credential payloads and both policy bindings must match the approved identity. An expired token or policy is reported separately, without renewal or any readiness claim.

Only allowlisted booleans, the proposed run label, and a SHA256 plan fingerprint may be logged. No token, key, ciphertext, account/calendar identifier, policy reference, or raw group identifier is emitted. The fingerprint binds the proposed run, clinic, privately derived READ group, binding-source hash and current ACL-source hash. It is a plan identifier, not consent or custody authorization. It must be revalidated by any future separately approved executor.

The proposed label `nia-pilot-20261114-v1` has not been registered, scheduled or verified unused in the connected database. That verification is part of the blocked inspection. No fingerprint has been produced yet; do not substitute a fixture value or the historical schema rehearsal group.

Scope/config inventory only reports whether rows exist. It does not validate their contents. Current service scope, actual custody, runtime ACL, current authorizations, professional acceptance and the complete operational flow still require evidence before START.

## Validation

11 synthetic encrypted-record tests passed, covering legitimate binding, foreign account/scopes/envelope, inactive principal, locked enrollment, reused run, nonempty approvals, imminent window, enabled WRITE action, expired token/policies, secret redaction and forbidden secondary transactions. The 9 existing connected execution-boundary tests also passed. The source binding exactly matches the pinned remote commit.

The preparation receipt `docs/evidence/next-pilot-scope-plan-preparation-20261114.json` preserves the initial blocked status and restoration. Use the connected receipt above for the subsequent authorized execution.
