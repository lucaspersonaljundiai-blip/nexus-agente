# NEXUS V6 — implantação isolada e gates operacionais

**Estado verificado em 15/11/2026: STANDBY V6 DEPLOY LIVE; AGENDAMENTO REAL AINDA BLOQUEADO.**
Este documento separa a implantação técnica do serviço do início do piloto WhatsApp.

## Serviço V6 criado

- Serviço Render: `nexus-v6-standby-teste` (`srv-dbt3p661egvs73fb8q7g`)
- URL: https://nexus-v6-standby-teste.onrender.com
- Painel: https://dashboard.render.com/web/srv-dbt3p661egvs73fb8q7g
- Plano: `free`; região: Virginia; branch: `feature/v6-independent-pilot-20261115`
- Auto-deploy: desligado (`autoDeploy=no`); implantação manual.
- Deploy live atualizado: `dep-dbt41sjbc2fs73d2bun0`, commit `c242aa348f71ca26432302c02dbf65888918fb0f` (15/11/2026 20:32:41 BRT). Deploy anterior: `dep-dbt3vhs9v7es73c4ssc0` no commit `209230a1`; primeiro deploy: `dep-dbt3p6e1egvs73fb8r1g` no commit `27b7a0dd`. Auto-deploy permanece desligado.
- Build confirmou `gunicorn==26.2.0` instalado e worker iniciado na porta 10000.
- Aplicação: `scripts.v6_standby_wsgi:application`.

## Contrato do standby (intencionalmente fail-closed)

- `GET /healthz`: liveness somente; 200 não significa prontidão para reservas.
- `GET /readyz`: 503 até autorização/integração completa.
- `GET/POST /webhooks/whatsapp`: 503; não processa corpo nem aceita mensagem.
- Rotas de agendamento/admin não existem (404).
- Nenhuma variável de segredo foi adicionada ao serviço. Não chama PostgreSQL, Google ou Meta.
- O serviço é public-facing por ser um Render Web Service, mas o código atual não oferece rota de leitura/escrita de dados nem agendamento. Não apontar o webhook da Meta para ele.

## Evidências de código

- GitHub Actions no commit `84e130f4b7191359a86b37245bb247b72bf8e4d0`: unitários, PostgreSQL descartável e regressão offline passaram. A V6 reconhece a redelivery exata do primeiro clique Meta como `SELECTION_REPLAY`, inclusive depois da segunda confirmação, sem reabrir nem sobrescrever a seleção. A prova de readiness agora verifica índices únicos, ACLs sem PUBLIC e papel runtime de privilégio mínimo.
- Testes de PostgreSQL executam exclusivamente no banco efêmero do GitHub Actions, não no Render.
- A conta Google conectada ao ChatGPT tem acesso de proprietário ao calendário secundário `NEXUS — Testes`; houve criação e readback de evento técnico sem convidados. Essa evidência pertence ao conector do ChatGPT, **não** ao OAuth backend NEXUS.
- A inspeção externa do banco Render foi recusada pela allowlist vazia; isso é esperado. Não abrir a allowlist para contornar a rede privada.

## Recursos Render preexistentes preservados

- `nexus-agenda-login-teste` (`srv-dbqgsqgn74is73c5hn40`) continua no commit/branch anterior.
- `nexus-whatsapp-entrada-teste` (`srv-dbqgbnmi0phs73cjgfp0`) continua no commit/branch anterior.
- PostgreSQL `nexus-whatsapp-inbox-teste-2xft` (`dpg-dbqggalbedkc73dhkn30-a`) permanece disponível, região Virginia, allowlist sem IPs.
- Nenhum serviço V5/produção foi alterado; nenhum serviço pago foi acordado ou criado.

## Probe interno de PostgreSQL sem Shell — preparado, não ativado

O serviço standby pode executar **uma única checagem SQL de metadados durante a inicialização**, somente se a equipe configurar explicitamente:
- `NEXUS_V6_READONLY_PROBE=YES` no ambiente privado do Render;
- `NEXUS_V6_PRIVATE_DATABASE_URL` como **segredo interno**, apontando para o banco de teste conhecido com usuário de runtime de privilégio mínimo (nunca o proprietário do banco);
- driver `psycopg[binary]==3.2.13` no build do serviço/runner, além de `gunicorn`. **Atualmente o build do standby instala somente Gunicorn**; portanto a checagem SQL não poderá funcionar até uma implantação privada revisada incorporar esse driver;
- pré-requisitos: schema `nexus_v6_test` criado após revisão independente, grants limitados, `current_database()` esperado, função `locked_run_state` protegida e índices únicos presentes.

O probe agora valida a URI **antes de abrir qualquer conexão**. Aceita somente `postgresql://` ou `postgres://`, host privado de teste `dpg-dbqggalbedkc73dhkn30-a` (ou `.internal`), database `nexus_whatsapp_inbox_teste`, usuário específico `nexus_v6_runtime`, porta 5432, senha configurada exclusivamente no Render e TLS com pelo menos `sslmode=require` (ou `verify-ca`/`verify-full`). Rejeita IP/host externo, usuário proprietário `nexus_inbox_teste`, banco errado e opções de conexão não autorizadas. O código nunca copia a senha para logs. O papel `nexus_v6_runtime` precisa ser provisionado de forma autenticada antes; ele não nasce automaticamente na implantação standby. O build Render atual instala só Gunicorn e exigirá o driver PostgreSQL pinado para essa opção funcionar.

**Nunca** inserir URL/usuário/senha em GitHub, variável pública, query string, mensagem, issue ou log. A checagem retorna apenas `DB_STRUCTURE_READY_NOT_OPERATIONAL` ou `DB_PROBE_DENIED_OR_INCOMPLETE`, sem revelar DSN, consultas, linhas de pacientes ou erros privados. O comando permanece opt-in; nenhuma rota HTTP o invoca. Mesmo após sucesso, `/readyz` e `/webhooks/whatsapp` continuam **503**, pois isso NÃO comprova OAuth Google, linha Meta V6 nem agendamento.

A preparação de código e os testes unitários **não equivalem à ativação da conexão real**. Não habilitar flag com DSN de proprietário, não abrir IP allowlist e não apontar Meta para standby.

## Gates ainda necessários antes do teste real

1. **Revisão de segurança independente da PR #284** e aprovação da implementação final.
2. **Conexão interna ao PostgreSQL** a partir de um processo privado/autorizado; confirmar schema `nexus_v6_test`, tabelas, índices, grants e política de migração. Criar um papel de runtime dedicado e executar `migrations/v6_runtime_grants_template.sql` como proprietário do schema, passando `v6_app_role`; o template concede USAGE no schema, **somente SELECT em `runs`** e **SELECT/INSERT/UPDATE apenas em `bookings`, `leases`, `offers` e `outbound_attempts`**, além de EXECUTE na função restrita `locked_run_state(TEXT)`. Não concede CREATE, DELETE, TRUNCATE nem privilégios a PUBLIC. **Nunca conceder UPDATE em `runs` ao runtime** para fazer START funcionar: `V6RunController` e `V6PgLifecycle` exigem conexão **separada, autenticada e autorizada de operador/controle**, não reutilizável no webhook público. A conta de controle também não deve ser entregue ao worker Meta/Calendar. Validar o runtime com `SET ROLE` na CI descartável e pela probe privada read-only antes de START. A readiness probe verifica os índices únicos e esses limites sob o papel runtime. Nunca executar fixtures, TRUNCATE ou migração em produção. Aplicar DDL apenas depois de verificar que o banco/namespace é o correto.
3. **OAuth do backend NEXUS** com consentimento de operador, escopos READ/WRITE e calendário secundário exclusivo. Provar `events.list`, CREATE fictício e GET/readback pelo identificador determinístico usando as credenciais do próprio backend.
4. **Integração Meta isolada** com app/phone-number ID de teste, HMAC, remetente explicitamente autorizado, deduplicação, persistência antes do ACK, e confirmação em dois cliques.
5. **Executor privado real** composto com o store/ledger, lease durável, gate de operador/profissional, reconciliação e watchdog. Não expor comando START público.
6. **E2E controlado** apenas com o destinatário de teste autorizado: disponibilidade, duas confirmações, um único CREATE, readback, recibo persistido, áudios/imagem/botões e fuso `America/Sao_Paulo`.
7. Revisar evidências sanitizadas e rollback antes de qualquer promoção. Não promover automaticamente para clínicas.

## Limite de execução atual

As ferramentas disponíveis nesta sessão permitem consultar metadados e logs do Render, criar serviços web públicos e atualizar variáveis, mas não fornecem terminal/shell dentro da rede privada nem fluxo interativo de consentimento OAuth do backend. Portanto, não é possível executar o passo 2 ou concluir o OAuth sem uma sessão privada/autenticada autorizada. Não substituir esse acesso por abertura de IP allowlist, segredo copiado para chat, serviço pago novo ou contorno de autenticação.

**Conclusão:** a V6 está implantada como standby seguro, não como agendador operacional. O primeiro teste real de WhatsApp permanece bloqueado pelos gates 2–5.


## OAuth WRITE do NEXUS: reutilização do cofre existente (implementado, não ativado)

O adaptador privado `scripts/v6_existing_google_write_vault_adapter.py` reutiliza os componentes existentes `PostgresWriteCredentialVault` e `PostgresWritePolicyRepository` em vez de criar novo login OAuth. Somente o processo backend com `OperatorContext` autenticado e atual pode chamá-lo. O código consulta o snapshot de credencial WRITE cifrado e a política atual, compara operador, clínica, **agenda secundária explícita**, conta Google, profissional, unidade, consentimento, versão da política e referência da credencial.

O candidato fica **desativado por padrão** e é construído apenas após uma política `create_authorized=True`, `clinic_write_consented=True`, `paused=False`, `revoked=False`, escopo WRITE e prazo válido. Uma nova verificação de política e cofre ocorre imediatamente antes de qualquer POST, junto à guarda externa de lease/operador. Uma mudança de versão/revogação de política ou token após o GET bloqueia o CREATE. O teste do commit `2e8df30c` cobre revogação **entre GET e POST**, sem segunda chamada ao Google.

**Atenção:** essa fábrica é somente uma ligação de objetos já autorizados; não cria `OperatorContext`, concessões, tokens, permissão de clínica, nem prova de que a conta foi autenticada na implantação Render. A conta Google conectada ao ChatGPT não concede acesso ao processo NEXUS. Credenciais e chaves jamais são copiadas para GitHub, URL, logs ou chat.

Para o primeiro teste real, um executor autorizado deve: (1) confirmar cofre e política existentes no serviço privado; (2) prover o `OperatorContext` vigente e credencial sem revelar o token; (3) injetar o candidato no `V6ConfirmedPrivateExecutor` com transporte HTTPS revisado e guardas de profissional/lease; (4) criar e ler de volta UM evento fictício na agenda `NEXUS — Testes`, vinculado a operação/recibo durável, sem promover a produção. Isso deve ocorrer **dentro do ambiente privado** com a identidade mínima necessária.


## Integração da V6 com o cofre READ e o transporte Google HTTPS (implementação em branch, **não ativada**)

- `scripts/v6_existing_google_read_vault_adapter.py` usa o `PostgresOAuthStorage.load_read_credential(VerifiedAccountBinding)` existente. Exige `OperatorContext` autenticado, escopo **READ-only**, calendário secundário exato, profissional/unidade vinculados, sessão e token válidos, além de autoridade do operador verificada antes **e depois** do Google GET. Retorna apenas `GoogleBusySnapshot`; uma agenda sem bloqueios **não prova uma vaga disponível**. O motor de regras deve validar as vagas previamente aprovadas.
- `scripts/v6_existing_google_write_vault_adapter.py` usa o cofre WRITE e a política atual do backend. Recusa revogação, pausa, cliente/agenda divergentes e alterações de versão/credencial durante a operação. `enable_google_https_transport=True` exige opt-in adicional, sempre com `enabled=True`, e cria transporte usando o **mesmo token em memória** do cofre.
- `scripts/v6_google_https_transport.py` transmite apenas `GET` e `POST` com corpo estrito de evento **fictício** em `https://www.googleapis.com/calendar/v3/calendars/<agenda_de_teste>/events`. Host, calendário, Authorization e método são fixados; redirecionamentos, retries automáticos, attendees, títulos com dados pessoais, consultas em outra agenda e respostas excessivas são recusados. Não lê variáveis de ambiente nem inicia rede ao importar ou construir.
- Os testes dos adaptadores usam cofres, políticas, leitores e HTTP simulados. O teste WRITE revoga a política **depois de GET e antes de POST**, verificando que nenhuma criação acontece. A integração Meta/PostgreSQL com Google falso continua validada separadamente.

**Gate para uso real:** um processo privado autorizado do Render precisa acessar as tabelas/cifragem e políticas reais do cofre, obter uma sessão de operador corrente, prover transporte/lease, verificar disponibilidade via READ com regras próprias de slots e somente então usar o WRITE com readback e recibo. A conta Google conectada ao ChatGPT não é credencial do backend. A presença do código e CI verde não autoriza ativar a V6.


## Emissão de ofertas sem inventar vagas (código testado, ainda sem Meta real)

O novo `scripts/v6_scoped_offer_availability.py` produz um callback de aprovação que `V6PgOfferStore.issue_once` pode chamar antes e dentro da transação curta: só aprova `V6Offer` de até 8 opções se cada identificador pertencer a um `Slot` configurado no **motor de regras existente**, com status `available`, versão de origem, profissional/unidade corretos e timestamp ISO exato. Além disso exige `GoogleBusySnapshot` com mesma agenda e profissional, cobertura integral da janela e leitura feita há no máximo 2 minutos; bloqueios do Google e suas margens de atendimento não podem cruzar nenhuma opção. Exige `local_authority` do backend em cada verificação para os demais recursos/restrições locais.

O motor NÃO transforma uma agenda vazia em horário livre. Uma oferta sem `Slot` cadastrado, snapshot vencido, conflito de calendário, autorização local revogada, divergência de fuso ou horário, ou fonte sem `source_version` é negada. A integração `test_v6_pg_offer_flow_integration.py` cobre emissão durável e revogação local em PostgreSQL descartável, sem enviar Meta real. A operação de escrita de calendário no segundo clique ainda exige o executor privado, nova autorização e lease.


## Defesa contra disponibilidade desatualizada após dois cliques

**Controle acrescentado (CI real, não ativação do serviço):** `scripts/v6_fresh_prewrite_availability.py` contém `V6FinalSlotReadAuthority`. Um horário não pode ser reservado apenas com a leitura de calendário feita na emissão da oferta: entre o primeiro clique e a confirmação, outro profissional/sistema pode ocupar a agenda. A autoridade exige um `Slot` cadastrado pela NIA com `source_version`, horário, duração, profissional e unidade iguais ao `WriteIntent` efetivamente selecionado; relê o Google através de leitor OAuth READ confiável **a cada chamada**, cobrindo todo o intervalo, com evidence timestamp atual e aprovação local revalidada antes/depois da leitura. Conflitos e buffers de compromissos bloqueiam a operação.

`V6ConfirmedPrivateExecutor` exige essa autoridade tipada quando `enabled=True`, e o `execute()` verifica um primeiro snapshot atualizado **antes** de registrar a tentativa irreversível de escrita, após o GET que pesquisa seu ID determinístico. Uma segunda leitura obrigatória ocorre dentro do guard `prewrite`, depois do GET do `CalendarWriteCandidate` e imediatamente antes do POST, enquanto o lease de provedor está ativo. Se o primeiro check falhar, a operação permanece `CLAIMED` sem `write_attempted_at`; se o segundo falhar após registro de tentativa, permanece pendente para reconciliação e **nenhum POST é emitido**. A verificação de um recibo `CONFIRMED` via GET readback continua separada e não exige supor que o próprio evento ainda não ocupe o horário.

**Prova automatizada:** `tests/test_v6_fresh_prewrite_availability.py` e `tests/test_v6_pg_confirmed_executor_integration.py` verificam ocupação após os cliques e durante o GET, revogação, snapshot vencido, incompatibilidade de agenda/horário e falha do leitor; a contagem de POST Google falso permanece zero nos casos negados. A integração PostgreSQL é em banco **descartável**. Não se trata de bloqueio transacional entre Google e NEXUS: um terceiro pode criar compromisso após o último GET. O piloto exige agenda exclusiva e procedimento operacional de resolução de concorrências.


## Bloqueio adicional de mídia: catálogo presente ≠ entrega aprovada

**Auditoria de 16/11/2026:** o catálogo existente `nexus_integrado/nexus_adaptacao/nia_audio_catalog_v1.json` tem 30 clipes com integridade/identidade de arquivo verificada, mas declara **`status=ASSETS_ORGANIZED_NOT_INTEGRATED`** e **`activated=false`**. Contagem efetiva: **0/30 `delivery_enabled=true`**, **0/30 `listening_reviewed=true`**, **0/30 `transcript_verified=true`**. Inclusive o clipe de boas-vindas `nia_boas_vindas_v1` está marcado com `delivery_enabled=false` e `listening_reviewed=false`. Não confundir `approved_catalog()` (verificação de SHA/manifesto) com aprovação do conteúdo para envio.

A imagem de apresentação tem hash e tamanho pinned em `nia_welcome_image.py`, e a existência dos bytes foi testada no CI; isso **não** demonstra upload da imagem para a conta Meta nem existência de `media_id` vigente. O adaptador histórico só envia se `ImageRegistry.lookup()` comprovar registro autorizado e recente, com recibo. A V6 isolada ainda **não** possui seu próprio ciclo validado de upload/envio de mídia, e NÃO deve herdar os privilégios ou recibos da V5 por atalho.

**Critérios antes de declarar áudio + imagem prontos:** (1) revisão auditável por escuta dos clipes selecionados e aprovação específica do conteúdo/roteiro; (2) ativação explícita da entrega por clipe após revisão e novo hash pinned; (3) upload autorizado em conta Meta de teste, `media_id` vigente e recibo de envio real apenas para destinatário/test phone autorizado; (4) consentimento e modo áudio/texto da conversa persistidos em storage V6 mínimo, com mensagem de texto padrão se mídia falhar; (5) idempotência e sem retry cego em resultado desconhecido. Nenhum desses itens está provado por simples teste de integridade de bytes.

**Estado correto para demonstração:** os arquivos de mídia estão organizados, mas a entrega no WhatsApp V6 **ainda não está liberada nem comprovada**. Não enviar arquivos marcados com `delivery_enabled=false` apenas para concluir rapidamente o piloto.

**Gate programado para futuras integrações de mídia:** `scripts/v6_media_release_gate.py` verifica novamente o SHA256 pinned do catálogo, rejeita campos duplicados/arquivo modificado e só reconhece um clipe como elegível se o catálogo inteiro declarar `status=DELIVERY_REVIEWED_V1`, `activated=true`, e esse clipe tiver `listening_reviewed=true`, `delivery_enabled=true` e modo `audio_and_text_when_authorized`. **Os 30 clipes atuais são negados.** `media_release_state()` permanece `image_meta_media_id_verified=false` e `media_delivery_proven=false` até existir verificação externa real. Essa função ainda NÃO está conectada a um remetente de mídia V6; o futuro worker deve aplicá-la juntamente com aprovação de destinatário e registro de tentativa/recibo durável em namespace independente, sem reutilizar permissões V5. Testes offline `tests/test_v6_media_release_gate.py` comprovam negação atual e futura seleção explícita sob manifesto novo aprovado; não enviam conteúdo ao WhatsApp.


## Outbound WhatsApp de 2 cliques — caminho privado V6 (código + CI; NÃO ativo no Render)

**Lacuna corrigida:** os primeiros módulos de WhatsApp V6 só planejavam menus (`send_performed=false`) e recebiam escolhas assinadas; não enviavam os botões. A camada nova incorpora:

- `scripts/v6_meta_outbound_payload.py`: transforma um menu de opções **NXS6 HMAC** da NIA no payload oficial WhatsApp Cloud API `interactive.button`, com `recipient_type=individual`, até **3 botões** e textos/horários aprovados. Paginação/listas com mais opções falham fechadas: não se permite navegar pelo WhatsApp sem validação de reply/navegação equivalente. Não se envia nem se confirma agendamento nesta função.
- `scripts/v6_meta_test_transport.py`: somente um POST ao endpoint oficial `graph.facebook.com`, sem redirect/retry, com token recebido exclusivamente do host privado. **Recusa expressamente a linha TESTE legada da V5**; o host deverá fornecer e comprovar uma linha WhatsApp de teste **dedicada à V6** e um remetente permitido, sem modificar assinatura/webhook da V5. Só relata `ACCEPTED`, `REJECTED` ou `UNKNOWN`; aceitação Meta **não comprova entrega**.
- `migrations/v6_independent_test_schema.sql`: nova quinta tabela `nexus_v6_test.outbound_attempts`, sem número do paciente, texto ou mídia; grava somente digest HMAC do destinatário, da mensagem e do provider ACK, com chave única por mensagem e **por fase (SLOT/CONFIRM)**. Um `ATTEMPTED` é COMMITADO **antes** de HTTP. `scripts/v6_pg_meta_outbox.py` garante um POST por oferta/fase, valida execução e consentimento sob lock, revalida autorização antes do POST e **nunca reenvia** se resposta/comit Meta forem desconhecidos. O papel de runtime recebe `SELECT/INSERT/UPDATE` somente nas tabelas listadas e `SELECT` de runs/execução da função lock (não recebe DELETE/TRUNCATE/CREATE/UPDATE de runs). O teste READ-only de readiness agora exige o quinto objeto/índice e os privilégios mínimos.
- `scripts/v6_private_meta_menu_sender.py` + `V6PrivatePilotComposition.send_slots_once` / `send_confirmation_once`: enviam os dois menus **somente** por comando do executor privado habilitado, depois de oferta/primeiro clique persistidos, no mesmo destinatário, telefone e chave HMAC do ingresso assinado. Não expõem HTTP de START, não chamam Google e não geram mídia.
- `scripts/v6_pg_lifecycle.py`: tentativas Meta `ATTEMPTED` ou `UNKNOWN` impedem fechar automaticamente a execução e aparecem como `outbound_unresolved`; uma execução com qualquer envio não é considerada vazia. Recibos Meta de entrega `delivered/read` ainda não foram comprovados neste caminho.

**Prova automatizada:** `tests/test_v6_meta_outbound_payload.py`, `test_v6_meta_test_transport.py`, `test_v6_pg_meta_outbox_integration.py` e `test_v6_pg_confirmed_executor_integration.py` (incluindo cenário integrado: **Meta outbound fake → webhook Meta assinado fake → 2 cliques → PostgreSQL descartável → 1 CREATE Google fake**). Também testam concorrência de trabalhadores, replay, revogação, timeout/resultado incerto, token/recipient errado e recibo local sem COMMIT.

**Não declarar WhatsApp V6 real pronto:** o serviço Render `nexus-v6-standby-teste` ainda executa o standby com webhook/readyz 503 e não possui credenciais do backend, login de runtime PostgreSQL, número Meta V6 separado, webhook Meta inscrito, token OAuth WRITE real ou `media_id` dos clipes/imagem. Essas integrações exigem autorização/credencial nos ambientes corretos, não sinalizadores falsos de CI.



## Instalação atômica do namespace V6 — preparação, NÃO executada no Render

`scripts/v6_private_schema_installer.py` implementa um bootstrap **privado e de uma execução**, com transação única para as cinco tabelas, função protegida, índices e GRANTs revisados. Só executa quando **todos** estes requisitos forem verdadeiros:

- Ambiente privado de teste autenticado pelo operador (não webhook, navegador público, CI com credenciais Render, V5 ou produção).
- `NEXUS_V6_PRIVATE_SCHEMA_INSTALL=YES`, `NEXUS_V6_MIGRATION_ADMIN_DSN` em segredo do backend (somente host interno `dpg-dbqggalbedkc73dhkn30-a[.internal]`, banco `nexus_whatsapp_inbox_teste`, proprietário `nexus_inbox_teste`, TLS pelo menos `require`).
- Papel PostgreSQL **preexistente com LOGIN** `nexus_v6_runtime`, senha gerenciada exclusivamente como segredo do executor privado, e sem privilégios elevados ou herança de conta administrativa. Um papel `NOLOGIN`, mesmo que funcione com `SET ROLE` em testes, **é recusado** antes do DDL porque não consegue autenticar a sondagem privada real. O bootstrap não cria logins, senhas ou papéis; o exemplo de CI usa `LOGIN` sem senha e não representa credencial de produção.
- Revisão independente das duas migrações; o operador calcula o SHA256 combinado por `approved_manifest_digest(*reviewed_sql_files())` depois de conferir o conteúdo e define `NEXUS_V6_REVIEWED_SQL_SHA256` **apenas no ambiente privado**. Arquivo alterado após a revisão falha fechado.
- Python com driver `psycopg[binary]==3.2.13` instalado nesse **executor privado**. O standby web gratuito atual instala somente Gunicorn, portanto não executa esse comando automaticamente.

Após preparar esses controles de forma autenticada, executar **uma vez** no contexto privado:

```sh
python -m scripts.v6_private_schema_installer
```

Somente a saída categórica `V6_PRIVATE_TEST_SCHEMA_INSTALLED_NOT_OPERATIONAL` indica conclusão do bootstrap. Erro, replay, schema preexistente, database/owner divergentes ou grants excessivos resultam em `V6_PRIVATE_SCHEMA_DENIED`; **não tentar reinstalar às cegas depois de um resultado incerto**. Inspecionar o resultado read-only com o papel runtime e conciliar antes de avançar. A implantação do schema não implica consentimento Google, autorização Meta, entrega de mídia, clínica inscrita ou START WhatsApp.

**Evidência do código, não do banco Render:** no GitHub Actions, `tests/test_v6_private_schema_installer_integration.py` instala no banco PostgreSQL descartável `nexus_v6_ci` usando o núcleo transacional, verifica o probe com papel runtime e bloqueia uma segunda instalação. A ferramenta CLI de produção tem restrições adicionais a host/owner/banco privados e nunca é executada no CI com um DSN de produção.
