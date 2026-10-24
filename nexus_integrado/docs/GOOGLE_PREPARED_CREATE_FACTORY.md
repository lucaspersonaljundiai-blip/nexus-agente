# Factory privada CREATE — preparada, sem rota e sem prontidão presumida

Skynet, 24/10/2026. Base local `7dbd2457f93dd0141afbe04003d299e341e9fa5b` (composição existente).
Somente três arquivos novos: `google_create_runtime.py`, teste focado e este
contrato. Nenhuma alteração em writer/coordenador, journal/owner, Morpheus,
configuração, transporte, OAuth, schema ou aplicação publicada.

## Composição reutilizada

`build_google_create_booking(env, schedule_source=..., owner=..., transports=...)`
retorna o `GoogleCreateBooking` existente, NÃO aplicação HTTP ou endpoint.

1. Antes de construir adapters, exige `enabled is True`,
   `NEXUS_GOOGLE_CALENDAR_CREATE_ENABLED='1'` e
   `NEXUS_GOOGLE_CALENDAR_READ_ENABLED='1'`. Sem PR64/65 importáveis, falha antes
   da factory de leitura, claim, conexão ou provedor. Não procura fixture.
2. Copia o ambiente e chama `build_calendar_reader` existente. Reutiliza seu
   resolver EXATO e loader de política para `GoogleOperatorAvailability` e
   `GoogleCreateBooking`. Não cria sessão paralela ou nova origem de bindings.
3. Reutiliza da instância real `PostgresOAuthStorage` somente a custódia de
   connect/cipher/index para criar as classes existentes
   `PostgresWritePolicyRepository` e `PostgresWriteCredentialVault`, então o
   `GoogleCurrentCreateAuthorizationVerifier`. NÃO lê/promove readonly, copia
   token ou inventa `CurrentCreateAuthorization`. Tabelas/propósitos WRITE e
   política atual continuam separados. Schema/ACL/chaves não são provisionados.
4. O mesmo `NEXUS_GOOGLE_BINDINGS_JSON` já validado pela factory de leitura forma
   allowlist imutável de operador/clínica/agenda/sujeito. Fora dela, recusa antes
   de consultar política/cofre WRITE ou reclamar intenção. Consentimento/política
   DB atuais continuam exigidos e reconsultados pelo verificador existente.
5. Owner fornecido precisa implementar os três métodos do contrato confirmado
   exato: claim_confirmed/still_claimed/finalize_confirmed. O store Trinity antigo
   de booking/slot apenas não satisfaz essa interface. Construção/métodos com
   esses nomes NÃO comprovam confirmação durável ou exclusão de intervalo.
6. `schedule_source` é obrigatório, callable de repositório autorizado pelo host.
   `NEXUS_GOOGLE_CREATE_SCHEDULE_SOURCE='host_repository'` identifica esse input;
   não fabrica PostgreSQL, autorização de paciente ou configuração. O adapter
   existente `DurableAgendaScheduleSource` só é aceito em seu tipo exato, já
   enabled, com flag explicitamente `local_pilot_sqlite`. Nenhum SQLite é aberto,
   criado ou convertido em fonte de produção pela factory.
7. `transports` precisa ser dict exato das agendas configuradas para instâncias
   exatas `GoogleCalendarProcessTransport`, vinculadas à mesma agenda e já
   explicitamente habilitadas pelo host. Copia para mapping imutável; não aceita
   callback genérico, fallback ou seleção de transport factory pelo request.
   NÃO habilita processos ou a flag de aceite do host. O transporte concreto
   valida novamente método/URL/body completo. Limitações pós-spawn continuam.

Nenhum connect, clock, provider, subprocesso, repository lookup ou schedule lookup
ocorre ao construir. O objeto continua sem rota de mutação; invocação futura exige
confirmação durável, consentimento WRITE separado e autorizações atuais.

## Compatibilidade e limitações honestas

A factory deliberadamente usa interfaces internas da versão revisada:
`reader._resolve`, `_policy`, `_credential.__self__` e o store real
`_connect`, `_cipher`, `_index_key`; verifica o tipo exato de PostgresOAuthStorage.
Teste de drift retira o bound store e comprova falha fechada. Esse acoplamento
local é explícito; mudanças nesses componentes exigem revisão da composição.
Não é descoberta dinâmica de segredos nem leitura de credential readonly.

Ambiente/allowlist/map são snapshots da construção. Alterar o dict original NÃO
revoga instantaneamente o objeto; o host deve descartá-lo/reconstruí-lo para
mudanças de configuração. Revogação de política DB atual é conferida a cada uso.
Referências de adapters são trusted server objects: não devem ser modificadas
por input HTTP. A factory não cria um serviço global ou cache de autorização.

**Bloqueios mantidos:** owner de confirmação exata durável não implementado por
esta entrega; dependências PR64/65 não incorporadas; source de agenda/pedido
real, política/consentimento/vault WRITE, ACLs e aceite de subprocesso no host
necessitam verificação independente. Flags, callback host ou teste em memória não
provam esses requisitos. Não há nova aprovação de Google, Render ou E2E.

## Testes e fonte

Testes usam classes reais de adapters, resultados sintéticos de repositórios e
provider falso. DB, socket e Popen são bloqueados; nenhum processo filho é lançado.
Dependências originais PR64/65 carregadas somente por fixture byte-pinada descrita
em `GOOGLE_CREATE_BOOKING_COMPOSITION.md`, não copiadas para esta branch.

```sh
cd nexus_integrado
NEXUS_CREATE_DEPENDENCY_FIXTURE=/caminho/fixture PYTHONPATH=.:tests \
  python -m unittest tests.test_google_create_runtime -v
python -m py_compile nexus_adaptacao/google_create_runtime.py \
  tests/test_google_create_runtime.py
```

11 testes focados PASS; zero falhas/erros/skips com fixture. Cobrem gates e imports
faltantes antes de construção, mesma sessão, ausência de I/O, create+replay pela
composição verdadeira com doubles, allowlist anterior à escrita, snapshots de
configuração, revogação DB, owner/source faltantes, transport map exato, opt-in
local SQLite e drift interno. Sem fixture, nove testes de composição SKIP e dois
testes de gate executam; não apresentar esse resultado como aceite de integração.

Nenhum deploy, merge, credencial, grant real, HTTP, banco, schema, agenda ou custo.
