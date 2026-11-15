# Empty private test structure — owner authorization packet

Status: USER AUTHORIZED AND COMMITTED VERIFIED on the connected test database at 2026-11-14T14:15:24.050300785Z. One attempt; SQL hash unchanged. Zero approval rows, private ownership and runtime denial verified after COMMIT. Original FREE inert service restored LIVE at 2026-11-14T14:18:00.191643Z. See empty-private-structure-applied-20261114.json. Agenda ACL and actual pilot custody remain later unauthorized acts.

Action for approval: create the empty private approval table and its execution-claim retention protections in nexus_whatsapp_inbox_teste as nexus_inbox_teste, through the existing FREE private setup service srv-dbqjc0ec6qcc73fh2mag. SQL SHA256 ecca776129e33e5b2d414e8797488f8494f189ba1ddebb0fdb17e6f18aa4b728. This operation explicitly COMMITS the new structure and verifies it in a read-only transaction. It creates no approval record and gives runtime no access to those records.

The executor requires its own --owner-authorized-empty-private-structure flag, exact service/host/database/principal, verified SQL, TLS/SCRAM and PostgreSQL18 client. It refuses an existing structure, unsafe defaults, incorrect roles/ownership, an active or imminent window and enabled write flags. Failure after a possible COMMIT means STATE_UNCONFIRMED_DO_NOT_RETRY; no automatic retry, no assumption of rollback. Existing records are never replaced. The build client uses the existing verified package lock and temporary0600 passfile, prints sanitized status, and restores the inert service configuration after use.

After this specific owner authorization only:

    python -I scripts/run_authorized_connected_rollback_build.py --owner-authorized-empty-private-structure

The earlier user approval covered only the connected rollback rehearsal. It does not authorize this lasting schema change, permanent agenda permissions, a real custody approval or pilot activation.

Verification:13 native PostgreSQL18.7 fixture cases PASS, including5 permanent-install cases, plus9 execution-boundary unit cases PASS. The fake fixture COMMIT tests establish persistent empty private ownership, refusal of imminent windows and wrong principal, preservation of existing approval, and truthful handling of a post-COMMIT acknowledgement/verifier failure.

A504 also addressed entirely offline: rehearsal now checks the next30s before exclusive table locks and rechecks under lock; seven exact boundary scenarios, real concurrent SELECT, and a changed window between checks passed. Measured SELECT wait about0.331s includes a deliberately injected0.300s test delay; no connected latency guarantee is implied. See quiet-window-and-private-install-ready-20261114.json.

Agenda ACL/RLS installation is a later step because it must freeze an actual run and READ-credential binding group. The runtime and private custodian derive that group from the verified clinic/calendar/account HMAC. Synthetic rehearsal identifiers are not real pilot custody. The current pilot remains inactive.
