# Current test configuration authority: inspected and prepared

## Current status: inert structure installed and verified

The owner explicitly answered **Sim** to the exact Render deployment, inert installation and restoration request. Executed tested commit `b3a6e0294d3067ce6aa9a216a1d48c18f8577e07` once in deploy `dep-dbs96ebm8hqs73c3t7vg`. At `2026-11-14T16:58:46.865635033Z`, the private backend emitted **INERT_CONFIG_APPROVER_STRUCTURE_COMMITTED_VERIFIED**.

The new role remains **NOLOGIN**, no password was created, the authority table is empty, and all14 ordinary-runtime catalog images stayed unchanged. A new READ ONLY transaction verified the committed result. No provider call, real authority/content approval or pilot START occurred. The earlier automatic-review blocks below remain historical and are superseded for this exact installation by the explicit owner approval and completed execution.

Original inert service restored and verified LIVE: deployment `dep-dbs97h49v7es73c2kq7g`, original commit `b3c20085f03650fae2c16f3021f2c04783367196`, finished `2026-11-14T17:02:01.173197Z`. Original build/start, FREE plan and auto-deploy OFF preserved. The prior source-restoration block was also resolved by this explicit authorization.

Receipt: `docs/evidence/inert-config-approver-installed-20261114.json`. Do not rerun the install: its guarded source intentionally refuses existing authority structures. Real credential custody/role activation, scoped administrator grant, service content approval, current WRITE policy and pilot custody remain separate work.

## Historical inspection and preparation

Operational Calendar READ is proven separately in `docs/evidence/test-calendar-read-confirmed-20261114.json`: next24 hours,0 blockers, no availability assertion. The test ACL/RLS and operator Google login were also completed previously.

## Read-only connected findings

Inspection source `6850f92383f9e11dc4d738eb234fe6ccce6c52cf`, deploy `dep-dbs8bgafngtc73c1726g`, completed at `2026-11-14T16:01:49.062961987Z` without database mutation or provider call:

- Real protected binding integrity verified.
- Private owner has CREATEROLE, but the separate `nexus_pilot_config_approver_v1` role is absent.
- The entire `nexus_service_config_admin_v1` schema/grant table and protected approval-lock function are absent.
- Service configuration heads and operator scope remain empty.
- The existing WRITE policy retains enrollment authorization and clinic consent, is neither paused nor revoked, but is expired. CREATE/REFRESH/CANCEL/RESCHEDULE are all disabled.
- The session-margin query was false. It requires **more than15 minutes remaining**, so that result alone does not mean Google login failed or no session exists. The source output label was corrected to `approved_operator_session_has_15min_margin`.

Initial read-only attempt `9198a1e` stopped with42P01 on the absent grant table. The corrected inspector explicitly tests for missing schema/table before querying it; it did not install or backfill anything. Receipt preserves both attempts.

## Prepared application change, not yet deployed

`google_service_config_approval_ui.py` now accepts an explicit administrator-owned `NEXUS_SERVICE_CONFIG_APPROVAL_TARGET=current-test-v1` for the fixed current test host/database. Missing setting retains the old target; unknown target, foreign host/database, owner/runtime DSN and extra connection parameters are rejected. Only the dedicated approver role is accepted. The mobile entry point can lazily mount this existing protected approval UI only when its explicit enable flag is set; it never substitutes runtime/owner credentials and rejects environment drift.

6 unit regression cases pass, including current/legacy targets, foreign-role/host denial, explicit time coverage and disabled factory. No real approver credential, grant, content or approval was created by these application changes.

## Exact inert structure proposal

The pending operation is one transaction on `nexus_whatsapp_inbox_teste` under its existing private owner, installing only the missing configuration-authority schema/table/sequence/trigger, an isolated **NOLOGIN** approver role and a restricted lock function. **No password, login activation, role membership for the ordinary runtime, authority/content rows, WRITE flags, provider request or pilot START.** The empty grant table will still authorize nobody.

- SQL: `tools/twohour_pg_validation/activation/CURRENT_TARGET_CONFIG_APPROVER_STRUCTURE_REVIEW_ONLY.sql`, SHA256 `4d4b6e95e8ea4072d848bf1cf72bf0025c5dea00a7d084794b50927d443eb3c2`.
- Executor: `scripts/install_inert_test_config_approver.py`, SHA256 `eea818d038188890a74b8f1a6f7425703118829ed0a5e87ef66a29b637270701`.
- Tested source commit: `b3a6e0294d3067ce6aa9a216a1d48c18f8577e07`.
- Temporary setup build command: `pip install -r nexus_integrado/requirements-hosted-demo.txt && python -I scripts/install_inert_test_config_approver.py --owner-authorized-inert-config-approver-structure`.
- Existing FREE setup service `srv-dbqjc0ec6qcc73fh2mag`; retain inert start and auto-deploy OFF, restore original build/commit after the operation.

Default SQL ends in ROLLBACK. The fixed-target executor validates its SHA, executes guarded SQL, verifies the new role is NOLOGIN/non-super/non-BYPASS/non-inheriting/non-admin, grant table empty, function private-owner/SECURITY DEFINER/search_path=pg_catalog, and ordinary runtime has no membership/grant-table privileges. It compares all14 existing runtime catalog images before/after, commits once, then repeats verification in a new READ ONLY transaction. Uncertain COMMIT/post-check is never retried.

## Executed validation

Fresh native PostgreSQL18.7 cluster:6 tests PASS,0 failures/errors/skips. Covers committed inert role with unchanged14 runtime catalogs; default rollback preserving absence; refusal to replace existing schema or role; late PUBLIC grant causing complete rollback; and dedicated read/lock access without authority issuance while ordinary runtime cannot invoke the lock. The fixture was stopped/removed.

4 execution-boundary unit tests PASS: missing flag, wrong target, ambiguous COMMIT and post-COMMIT drift with one attempt and redacted errors.

## Current automatic-approval block

Saving this command was rejected by automatic review, which stated that the available permission covered workspace inspection rather than this specific persistent installation. The owner had already broadly authorized continuing work; that instruction remains recorded. Nevertheless the rejected save did not execute, and no alternative path was used. The inert structural installation is **not applied**.

The original build command was restored; the inert static start, FREE plan and auto-deploy OFF remain. Automatic review separately rejected the final redeploy of the original b3c20085 commit as lacking specific operational authorization. That submission did not execute; the modal was cancelled, with no retry or alternate deployment tool. The service therefore remains LIVE at the completed read-only inspector commit6850f923, under the unchanged inert static start. This distinction is deliberate: configuration restored, source rollback not executed. No private DB credentials are passed to the static process by its original start command.

After this structure, real credential custody/role activation, a real scoped administrator grant and actual service configuration approval are still separate from its mere existence. The current code, Google login and READ proof never fabricate those approvals.
