# NEXUS WRITE preparation 1.0.0-review

## Status
Prepared and tested locally; NOT applied to Render, Google, Meta or the remote database. No charges or paid resources created by this preparation. Source pinned in VERSION.json. SHA256SUMS freezes this release; modifications require a new version and review.

## Exact package scope
The controlled installer atomically installs the empty-target schema (14 source files plus the two reviewed Morpheus v3 constraint changes), the NEW immutable-window row-lock trigger and CREATE runtime column privileges (05+06). It performs no credential enrollment, policy insertion, participant registration, configuration approval, service deployment, Calendar call or WhatsApp send. Cancel/reschedule/refresh remain disabled and ungranted.

02 is SEPARATE enrollment-only ACL material, not implicitly applied by the controlled installer. Operational05 permits access to the encrypted WRITE credential payload, which also contains refresh material even though the access snapshot only returns the access token. This is a separate persistent-access expansion requiring explicit approval. Column grants are not row-level tenant isolation.

## Guarded execution contract
- Dedicated autocommit connection must be IDLE on entry; caller-owned transactions rejected.
- Explicit confirmed_reviewed_bundle opt-in, expected database/server address/port/migration-owner, PostgreSQL18 required.
- No legacy/partial targets tolerated: existing target relation/schema/function rejects before DDL.
- Restricted runtime role must exist, without elevated attributes, membership or ownership.
- pg_catalog-first search_path and explicit public CREATE; no unsafe PUBLIC/schema CREATE.
- Hash-pinned sources and single outer transaction. Trigger and locking privilege commit together.
- Effective allowlist verifies every target relation/column, schema, sequence, function, grant option and table MAINTAIN privilege, including default/PUBLIC grants.
- Do not bypass a rejection by weakening guards; examine target differences and issue revised reviewed version.

## Evidence
99 offline Python tests passed: WRITE39, CREATE28, occupancy13, supervisor19.
PostgreSQL18.7 isolated tests passed atomic rollback, effective ACL denials, concurrency single-winner, deferred-FK rollback, immutable journals, uncertain commit retention, restart persistence, v3 occupancy/buffers and adversarial privilege/default/search-path cases. Evidence logs preserve both discovered bugs and corrected passing results; final *fixed* and allowlist-final/maintain/vault logs supersede intermediate failures.
No test proves live Google consent, live event creation, live WhatsApp delivery or full deployed supervisor execution.

## Outstanding before remote execution
1. Fresh private read-only target audit using TARGET_READONLY_AUDIT.sql, including effective defaults/memberships and exact owner/server identity. Historical catalog inventory alone is insufficient.
2. User confirmation of concrete test DB schema/ACL batch and any host/callback configuration change; Google consent remains its own provider action.
3. Authenticated exact test service config/scope/WRITE policy and current session/READ authorization. No approval records may be fabricated.
4. Verified authorized test participant/Meta recipient mapping; legacy PAI does not mean Lucas.
5. Explicit future fictional booking details and independent CREATE gate; no unrelated production changes or new paid plan.
6. Record actual branch/commit of NEW hardening and controlled scripts before deployment. These release files have not been committed remotely by this preparer.

## Suggested staged authorization wording (internal draft, not sent)
“Você autoriza aplicar somente no banco de teste do NEXUS o pacote revisado de estruturas e permissões para preparar a criação de agendamentos fictícios? Ele inclui leitura da credencial de escrita criptografada e registros operacionais, sem liberar alteração de políticas, cadastro de participantes, remarcação, cancelamento ou renovação automática. Não altera produção nem contrata serviços. O consentimento Google e a ativação do teste continuam separados.”

Do not silently expand this wording to register OAuth redirects, enable a host, grant Google calendar.events or send a message. If those actions are to be bundled, describe them explicitly before confirmation.
