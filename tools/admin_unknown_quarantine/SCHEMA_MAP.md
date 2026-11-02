# Required physical schema map: exactly three tables

| Physical relation | Narrow roles |
|---|---|
| nexus_admin_recovery_v1.authorities | Explicit CLOSE_UNKNOWN_ONLY, SUCCEED_CLOSED_ONLY, ACTIVATE_SUCCESSOR_AND_START, RECOVER_AND_START_DISTINCT_CONTEXT, STOP_ONLY purposes; fixed payload/actor/current deadline/revocation. No wildcard purpose. |
| nexus_admin_recovery_v1.attempts | Durable single-use INTENT for exact authority/purpose/phase. CLOSE tuple, successor old tuple/new run, activation phase and control ordinal have purpose-specific unique indexes. |
| nexus_admin_recovery_v1.audit | Immutable verified result/ACK; composite FK to exact attempt and typed closure/successor lineage FKs. |

All previous stage-specific authority tables map to authorities; stage attempts and pipeline INTENT map to attempts; stage audits and pipeline ACK map to audit. SQL reads filter purpose and relevant phase. No compatibility views, secondary stage schema or new database roles are introduced. Existing refresh private_approvals/execution claims retain their original semantics and are never reset or reused as administrative authority.

STOP uses its own authority row, consumes only its three allowlisted protective phases, and never authorizes START. Any STOP intent prevents further forward execution, including a STOP admitted between normal INTENT commit and the effect. The parent SHARE/UPDATE lock ordering and second STOP check close that interval.

One review-only SQL file, ending ROLLBACK, proposes the schema. It checks runtime inherited/default ACLs and fails instead of silently applying unexpected access. No runtime grants or production DDL were performed. PR196 originals and the 11-table local design remain separately preserved. Future application must reconcile the actual target catalog before changing it; this work does not assume no other actor has changed production.

Independent review found and verified a STOP interleaving fix; no remaining concrete blocker was identified in the reviewed contracts. PostgreSQL enforcement remains unexecuted here. Do not equate offline model/static tests with a successful database migration or pilot.
