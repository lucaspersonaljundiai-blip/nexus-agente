# NEXUS V6 — COMEÇAR AGORA (ordem de execução, 16/11/2026)

**Objetivo único:** um agendamento fictício, com o destinatário de teste já autorizado, WhatsApp V6 → 2 cliques → PostgreSQL V6 → Google Agenda de teste → recibo persistido → confirmação. Não implantar em clínica.

## Não gastar mais tempo
O código V6 já tem unitários, transações PostgreSQL 18 descartáveis, regressão e smoke de standby aprovados. **Não pedir outra rodada desses testes antes de resolver o banco e as credenciais reais.** `LIVE` do standby não é `START`.

## Bloqueio exato, medido no Render
Em 16/11 10:20:39 UTC, no banco privado `nexus_whatsapp_inbox_teste` (PostgreSQL 18, serviço `dpg-dbqggalbedkc73dhkn30-a`), o diagnóstico READ ONLY confirmou:
- `nexus_v6_test`: **não existe**;
- `nexus_v6_runtime`: **não existe**;
- tabelas V6 persistentes: **0**.

Portanto, antes de testar o WhatsApp, precisamos **provisionar a identidade runtime e aplicar o esquema V6**. Nenhum clique público ou novo redeploy do standby resolve isso.

## Fazer — sequência operacional, sem repetir CI

### 1. Obter sessão administrativa SQL para o banco exato de TESTE
**Primeira tentativa, sem criar serviço ou gerar custo novo:** Render CLI oficial no PC do operador, autenticada pelo próprio Render. A documentação oficial descreve `render psql` como sessão gerenciada pelo Render, sem exigir colar credenciais: https://render.com/docs/cli-reference e https://render.com/tutorials/postgres-on-render/operations-and-troubleshooting . **Ainda não foi comprovado** se funciona neste banco com allowlist externa vazia. Não confundir a autenticação na CLI com permissão para DDL.

No PowerShell do PC do responsável, instalar a CLI apenas se ausente e executar:

```powershell
winget install render.cli
render login
render workspace set "My Workspace"
render psql dpg-dbqggalbedkc73dhkn30-a
```

**Somente leitura no primeiro acesso.** Executar primeiro os `SELECT` abaixo, conferir banco/owner/CREATEROLE e classificar role/schema. Se a sessão for recusada por rede/allowlist, **não abrir o banco à internet** nem inserir senhas neste chat. Registrar `BLOCKED_PRIVATE_ADMIN_SESSION` e usar uma sessão administrativa autenticada **dentro da rede do Render na mesma região**, em executor explicitamente autorizado. Os web services FREE existentes não oferecem Shell; os workers com Shell estão suspensos e não podem ser reativados sem decisão sobre possível cobrança. O conector Render disponível nesta conversa permite apenas SQL read-only, sem criação de roles ou tabelas.

**Importante:** mesmo que `render psql` funcione para a criação administrativa da role, o instalador `scripts.v6_private_schema_installer` exige DSN admin **interno**, executor Python privado, SHA de revisão e gate transacional. Não substituir isso por SQL copiado no prompt; se não existir esse executor, a role criada permanece em estado intermediário que exige a matriz HOLD/retomada abaixo. Não colocar DSN proprietário no WSGI/standby público, não criar banco novo, serviço pago, Workflow ou usuário padrão Render como atalhos.

Documentação de rede: https://render.com/docs/postgresql-creating-connecting e https://render.com/docs/free .

Dentro do psql, a PRIMEIRA ação é somente leitura:
```sql
SELECT current_database(), current_user, session_user;
SELECT rolcreaterole FROM pg_roles WHERE rolname=current_user;
SELECT to_regnamespace('nexus_v6_test') IS NOT NULL AS v6_schema_exists;
SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='nexus_v6_runtime') AS v6_role_exists;
```
**Parar** se banco for diferente de `nexus_whatsapp_inbox_teste`, se a identidade não for a proprietária autorizada `nexus_inbox_teste`, ou se faltar permissão `CREATEROLE`. Não procurar atalhos ampliando privilégios. Classificar a combinação de role/schema **antes de qualquer DDL**, com a matriz a seguir.

**Recuperação após interrupção entre role e schema (sem retry automático):**
- **role NÃO / schema NÃO:** fluxo inicial possível, somente após identidade, privilégios e revisão conferidos; criar role uma vez e aplicar instalador uma vez.
- **role SIM / schema NÃO:** `HOLD`. A criação da role ocorre antes e fora da transação do instalador. Auditar origem, LOGIN/NOINHERIT/privilégios, ownership e segredo sem expô-lo. Se tudo for aprovado, retomar **somente a instalação do schema**; não repetir `CREATE ROLE` nem redefinir senha automaticamente.
- **role SIM / schema SIM:** não repetir DDL. Realizar somente probe/readback autenticado como `nexus_v6_runtime`; divergência de estrutura ou grants é `HOLD`.
- **role NÃO / schema SIM** (ou qualquer metadado incoerente): `HOLD` para investigação independente; sem `DROP`, `REVOKE` ou recriação às cegas.

**O instalador é atômico para schema e grants, mas não para a criação anterior da role.** A revisão do Engenheiro/Guardião deve confirmar a retomada quando necessário; a existência de schema/role não equivale a `DB_READY`.

### 2. Provisionar e instalar sem expor senha
Na sessão administrativa privada aprovada, se todas as verificações anteriores passaram, provisionar **somente** o papel V6 com privilégios mínimos. Em `psql` interativo:

```sql
CREATE ROLE nexus_v6_runtime WITH LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD NULL;
```
Depois usar o comando **interativo do psql**, que solicita a senha sem colocá-la na linha de comando:
```text
\password nexus_v6_runtime
```
Guardar a senha em gerenciador seguro do Render. Nunca pôr senha no GitHub, shell, chat, log, URL pública ou frontend. A criação de role precisa de `CREATEROLE`; se o usuário atual não tiver, parar — não escalar privilégios por atalho.

**O instalador já implementado**: `scripts/v6_private_schema_installer.py`. Executá-lo **uma vez, no executor privado autenticado** como administrador do banco de teste, com:
- `NEXUS_V6_PRIVATE_SCHEMA_INSTALL=YES`;
- `NEXUS_V6_MIGRATION_ADMIN_DSN` armazenado no cofre **somente do processo privado**, ligado ao host, banco e proprietário exatos;
- `NEXUS_V6_REVIEWED_SQL_SHA256` calculado APÓS revisão independente dos arquivos `migrations/v6_independent_test_schema.sql` e `migrations/v6_runtime_grants_template.sql`;
- `psycopg[binary]==3.2.13`.

Comando **exclusivamente nesse ambiente privado**:
```sh
python -m scripts.v6_private_schema_installer
```
Resultado esperado: `V6_PRIVATE_TEST_SCHEMA_INSTALLED_NOT_OPERATIONAL`. Nunca rodar o script a partir do webhook/standby público, num banco que não seja o de teste, ou repetir instalação após resultado incerto. Se acesso administrativo SQL via `render psql` funcionar mas não houver executor Python privado, o operador deve usar um mecanismo privado de execução revisado; **não colar SQL manualmente sem o gate atômico e a revisão**.

### 3. Conferir banco e ligar provedores (sem simular)
Com runtime V6 próprio, executar uma única vez o leitor `scripts.v6_private_db_probe` sob segredo `NEXUS_V6_PRIVATE_DATABASE_URL` e `NEXUS_V6_READONLY_PROBE=YES`; exigir `ready_for_review=true`. Isso atesta **apenas banco**.

Depois, provar **no backend NEXUS** (não no ChatGPT) Google Calendar READ e WRITE em `NEXUS — Testes`, com evento fictício único + GET/readback. Confirmar linha e webhook Meta **exclusivos da V6**, HMAC, remetente autorizado, deduplicação e recibos. Não usar linha V5. Para mídia: catálogo aprovado/escutado e imagem com media_id/recibos; se mídia estiver pendente, não declarar áudio/imagem entregues.

### 4. START uma vez — piloto somente comigo
Com revisão independente, exclusividade de calendário, V5 impedida de competir, consentimentos atuais e gates reais positivos, criar **novo run_id** (não rearmar anterior) com janela operacional curta; ligar executor privado e iniciar somente para destinatário já autorizado. Conferir 2 cliques, horário Brasília, exatamente um CREATE no Google, readback, recibo PostgreSQL e confirmação. Falha/UNKNOWN → HOLD e reconciliação; **nunca repetir POST de CREATE às cegas**.

## Responsáveis e critério de aceite
**Trinity / executor:** não repetir CI nem chamar de teste real o standby. **Engenheiro/Guardião:** revisar uma vez o instalador e permissões do banco. **Operador com acesso administrativo Render:** obter sessão privada, provisionar role e instalar schema. **Skynet/NEO:** conectar backend Google e Meta V6 com as identidades autorizadas. Resultado final deve registrar somente: `DB_READY`, `GOOGLE_READ_WRITE`, `META_V6`, `E2E_ONE_BOOKING`, cada qual com evidência real; se faltar um, `START_NOT_DONE`.

**O que NÃO fazer:** criar serviço pago, acordar worker pago, abrir IP allowlist, colocar DSN proprietário em web público, modificar V5/produção, reutilizar linha Meta V5 ou considerar testes falsos como E2E.

**Painéis:** banco https://dashboard.render.com/d/dpg-dbqggalbedkc73dhkn30-a ; standby https://dashboard.render.com/web/srv-dbt3p661egvs73fb8q7g ; PR V6 https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/284 .
