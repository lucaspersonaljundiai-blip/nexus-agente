# Morpheus — cenários operacionais independentes, 23/10/2026

## Ambiente e versão
Fonte: GitHub atual, branch feature/nexus-meta-webhook-http-probe-20261021,
SHA d74c1ca5799f0d788c6a2b5f5ff10f282f723c85. Checkout parcial dos módulos e
testes necessários obtido por SHA, sem reutilizar backup histórico.
Simulador FamilyClinicPilot/TwoTesterBookingLab em memória; Python unittest.
socket.socket.connect bloqueado nos oito testes novos.
Não exercita entrada WSGI/HMAC, PostgreSQL, OAuth, Google Calendar ou Meta.
Não mede persistência após reinício nem isolamento multiclínica.
As identidades e horários são fictícios, definidos pelo simulador.

## Execução reproduzível
Na raiz nexus_integrado:

```sh
python -m unittest discover -s tests -p test_family_pilot_lab.py -v
python -m unittest discover -s tests -p test_two_tester_booking_lab.py -v
python -m unittest discover -s tests -p test_morpheus_operational_scenario_a.py -v
```

13 testes existentes: PASSOU, 13/13.
8 testes novos: 6 métodos aprovados, 2 métodos com falhas; o teste de exames
contém quatro subcasos falhos. Execução combinada local: 21 testes, cinco
registros de falha (quatro subcasos de exames e um de menu desatualizado).
As falhas permanecem explícitas: sem skip, expectedFailure ou afrouxamento
do aceite. PR deve permanecer rascunho até a correção da implementação.
A suíte completa do repositório possui falhas anteriores documentadas no #39.

## Matriz de evidência para #47/#48
| Etapa | Resultado nesta execução | Evidência e limite |
|---|---|---|
| WhatsApp assinado e commit durável | NÃO EXECUTADO | Usa chamadas Python e IDs sintéticos, sem HMAC/PG |
| Briefing com motivo, tipo e nomes de exames | PASSOU no caso completo; FALHOU no negativo | Resposta de presença aceita indevidamente como nome de exame |
| Disponibilidade | PASSOU somente lista fictícia | Usa FICTITIOUS_SLOTS; nenhuma consulta Google |
| Oferta e seleção | PASSOU no caso estável; FALHOU após concorrente | Número antigo muda de significado |
| Confirmação e revalidação | PASSOU no simulador | Sem reserva ao selecionar ou responder sim/ok; duas confirmações concorrentes têm um vencedor |
| Criação única | PASSOU somente reserva em memória | Replay idêntico retorna mesmo resultado, novo CONFIRMAR não duplica; zero eventos Google |
| Resumo ao médico | PASSOU somente consulta local | Briefing do horário confirmado coincide com o coletado; paciente não lê visão médica; nenhuma mensagem enviada |
| Remarcação e cancelamento (B/C) | NÃO EXECUTADO | Não inferir cobertura a partir do cenário A |
| Falhas (D) | PARCIAL | Corrida, replay, colisão de ID e acesso de paciente testados; timeout de API/reinício/tenant/OAuth não executados |
| Autorização real/segurança do piloto | NÃO VALIDADO E2E | Sem tokens, segredos ou participantes reais |

Nenhuma linha equivale a liberar os gates reais da #47.

## Falha 1 — briefing sem descrição dos exames
Reprodução: begin → motivo fictício → 1 (primeira consulta) → 1 (possui exames)
→ responder sim, tenho, nao sei ou 1 à pergunta de quais exames.
Esperado: solicitar descrição ou encaminhar o caso, sem tratar essas respostas
como nomes válidos de exame.
Observado: choose_slot, com briefing concluído.
Origem inspecionada: whatsapp_briefing_lab.advance_briefing, fase quais_exames,
valida somente quantidade/tamanho. Quatro casos mínimos no teste novo.
Não houve alteração nesse módulo nesta frente.

## Falha 2 — número de opção muda após outra reserva
Reprodução: A e B recebem o mesmo menu (1 = SEG 09:00); A escolhe 1 e confirma;
B responde 1 ao menu que recebeu.
Esperado: preservar a identidade da vaga escolhida ou rejeitar/atualizar o menu.
Observado: awaiting_confirmation para SEG 10:30. O código recalcula a lista de
vagas livres no momento da resposta e reaplica o índice antigo.
Não é prova de reserva silenciosa: ainda existe confirmação posterior com o
novo horário. É uma divergência entre a opção oferecida e a seleção interpretada.
Correção sugerida à frente técnica: vincular opções à versão do menu e ao slot
estável da sessão; revalidar disponibilidade sem reinterpretar o número.
Origem: two_tester_booking_lab._advance, fase choice. Não modificado aqui.

## Estado externo reconferido
HEAD e deploy Render permanecem d74c1ca; deploy dep-dbd9ltvb9u1s738tnr30
registrado live. Logs privados de 23/10 04:00 UTC mostram healthz 200,
conexão DB e tabelas, oito mensagens sandbox, um sent e um delivered.
Agregados não correlacionam a resposta; nenhum ensaio de provedor realizado.
OAuth/PG da Skynet continua reservado conforme #46; o pacote local reportado
pela Skynet não foi publicado nem verificado por esta execução.
PR #39 e ledger #41 preservados.

## Próximo passo
Corrigir os dois casos na frente técnica designada e reexecutar estes testes;
avançar B/C e testes independentes de retomada/isolamento com módulos duráveis
existentes. Somente após handoff versionado validar a composição OAuth/PG.

## Continuação B/C/D — 23/10/2026, rodada das 02:30 (São Paulo)

Esta seção atualiza os itens B/C/reinício/isolamento marcados NÃO EXECUTADO
na rodada A acima. Não altera o resultado vermelho dos testes de briefing/menu.

Fonte de execução: PR #59 em 3bed1a7146990ea0bab74c1c70c36eae298434a7;
runtime da base d74c1ca intacto. 23 arquivos-fonte necessários obtidos desse
SHA (dependências locais e quatro módulos de testes existentes).

### Resultado
- 216 testes existentes de BookingBridge, AdvanceBridge, CancelBridge e
  CalendarSaga: PASSOU.
- Seis novos testes independentes em test_morpheus_durable_scenarios.py:
  PASSOU (6/6).
- Suíte local combinada desses cinco módulos: 222 testes aprovados.
- Não inclui os testes A deliberadamente vermelhos nem representa a suíte
  completa do repositório. CI completa deve ser consultada no PR por SHA.

### Reprodução
Na raiz nexus_integrado:
```sh
python -m unittest discover -s tests -p test_morpheus_durable_scenarios.py -v
python -m unittest discover -s tests -p test_booking_bridge.py -q
python -m unittest discover -s tests -p test_advance_bridge.py -q
python -m unittest discover -s tests -p test_cancel_bridge.py -q
python -m unittest discover -s tests -p test_calendar_saga.py -q
```

### Evidências por cenário
| Cenário | Resultado | Evidência observada |
|---|---|---|
| B → C, criar/remarcar/cancelar | PASSOU no mock durável | Criação em s3, mudança para s0 mantendo um evento, cancelamento deixa zero eventos; revisões 1→2→3; replay não incrementa revisão |
| Retomada em processos distintos | PASSOU em SQLite | Subprocessos Python independentes reabrem os mesmos três arquivos; repetem remarcação/cancelamento sem duplicar efeitos |
| Queda após gravação do mock na remarcação | PASSOU | Agenda local mantém s3 e operação pending_external até reconciliação; outro processo confirma s0 sem nova revisão |
| Queda após cancelamento no mock | PASSOU | Vaga permanece indisponível localmente até reconciliação; depois é liberada uma vez |
| Resposta perdida depois de gravar | PASSOU | O mock aplica a mudança e lança TimeoutError; não há confirmação local antecipada; retomada reutiliza idempotência do mock e preserva uma única revisão |
| Clínica incorreta | PASSOU nesse caminho | Outra clínica não inicia cancelamento do booking e não encontra/processa/recupera a solicitação da primeira; mock fica inalterado |
| Corrida remarcar × cancelar | PASSOU | Duas threads disputam a mesma reserva: somente uma operação é preparada; a outra é rejeitada; vencedor é concluído em outro processo |

São arquivos SQLite reais, com transações e novos processos; o provedor continua
SQLiteMockCalendar. O teste de timeout depende da idempotência implementada nesse
mock, não prova suporte equivalente no Google. A corrida usa duas threads locais
e não comprova concorrência distribuída/PostgreSQL. Não houve conversa WhatsApp,
OAuth, evento Google, mensagem ao médico ou alteração no banco Render.
A remarcação testada é antecipação para s0; remarcação genérica para horário
posterior e cancelamento por paciente autenticado não foram demonstrados por
estes testes de bridges. A validação de clínica não substitui toda a autorização
HTTP nem cobre vazamento de dados em todas as camadas.

### Próximo passo atualizado
Manter os dois casos de aceite A como falhas abertas; reexecutar quando a frente
técnica fornecer correções. Após handoff OAuth/PG versionado, executar estes
cenários contra a composição de teste autorizada. Permanecem pendentes HMAC
até commit PG, resposta correlacionada/recibo e operações Google reais.
Nenhum arquivo runtime/OAuth/PG foi alterado; só testes e este relatório.

## Revisão independente OAuth v2 — 23/10/2026, 06:42 UTC

Resultado: **103 testes aprovados**, pacote original preservado. Estes testes
usam DBAPI simulado, AES-GCM real e um teste HTTP por TCP loopback; Google e
verificação de conta continuam simulados. Não são prova de PostgreSQL servidor,
OAuth Render, autorização de calendário ou entrega WhatsApp.

Origem revisada: NEXUS_PATCH_GOOGLE_OAUTH_HTTP_2026-10-23.zip, versão 2,
SHA256 `a4943e28ab1f1d1644bfc658f112feb5924f8f21e0a448aa8ce02854937e75f4`.
Os sete hashes SHA256 do pacote foram conferidos. Sete dependências foram
recuperadas do GitHub com os hashes de blob declarados no PROVENANCE,
base `1dbc49ccfd0e722a2fdeeeee80e17d8116fd45dc` (PR #26).
O HEAD de laboratório/deploy continua `d74c1ca`; nele faltam os três módulos
OAuth dessa base e seus três testes. O pacote não deve ser aplicado diretamente
ao deploy. Nenhum arquivo runtime da Skynet foi publicado ou modificado aqui.

### Tentativa PostgreSQL e limite observado

- PostgreSQL **16.15** compilado de fonte oficial, SHA256 do arquivo tar.bz2:
  `c1575341fa7bd40f5274ea465b34390f4dc64cdd0770af327005caaeb9f6b7ed`.
- Ambiente isolado de dependências: psycopg **3.3.6**, cryptography **50.0.2**.
- Criação de socket Unix: `Operation not permitted`.
- TCP em `127.0.0.1`: bind e HTTP local funcionam.
- Executor roda como root; `initdb` rejeita root. A troca para o usuário local
  sem privilégios falha em `runuser: cannot set groups: Operation not permitted`.
- Nenhum cluster foi inicializado, nenhum servidor PG foi iniciado, nenhum
  schema real foi criado. **Os 11 testes cliente/servidor NÃO foram executados.**
  Não houve tentativa de contornar a restrição de usuário, elevar permissões,
  alterar Render, abrir firewall ou conectar a banco remoto.

### Artefato revisável e próximo executor

`scripts/morpheus_oauth_pg_loopback_review.py` adapta somente o transporte
da fixture externa e a asserção de interface. O pacote da Skynet permanece
intacto. O runner fixa host/porta locais, verifica hashes, exige marcadores,
rejeita root e confere data_directory/roles/fsync/synchronous_commit/
full_page_writes antes do primeiro reset de schema. Os casos comportamentais
originais ficam inalterados, inclusive quatro corridas de oito processos,
rollback, commit com resposta perdida, cifragem, replay e restart.
Após validar a identidade do cluster, o runner tenta desligá-lo ao terminar.

Validação do runner nesta rodada: compilação Python e rejeição antecipada sem
opt-in/como root. **Transporte PG, multiprocessing e desligamento ainda não
validados em servidor**. A evidência da execução está em
`docs/evidence/morpheus_oauth_review_20261023.json`.

Preparar em executor que permita um usuário sem privilégios e PostgreSQL local:

1. Obter a mesma versão 2 e completar as dependências da base acima, mantendo
   os bytes originais. O runner rejeita hashes diferentes.
2. Criar cluster descartável sob uma pasta chamada `pg-local-lab`, pertencente
   ao usuário executor, com binários PG16 em `install/bin` e dados em `data`.
   Marcadores: `LOCAL_SYNTHETIC_ONLY` = `nexus-oauth-local-lab-v1`;
   `LOOPBACK_REVIEW_ONLY` = `morpheus-loopback-review-v1`.
3. Configurar apenas `listen_addresses='127.0.0.1'`, porta `55439`,
   `unix_socket_directories=''`, com durabilidade habilitada. Usar somente dados
   fictícios e autenticação local apropriada ao laboratório; não reutilizar
   credenciais ou bancos existentes.
4. Criar banco `nexus_oauth_lab`, administrador com nome do usuário executor
   e role `nexus_oauth_test_app` com LOGIN, sem superuser/createdb/createrole/
   replication/bypassrls. A fixture cria/resetará somente `nexus_oauth_v1`.
5. Executar com `NEXUS_OAUTH_LOOPBACK_REVIEW=local-synthetic-only`,
   `NEXUS_OAUTH_REVIEW_PACKAGE` apontando à pasta do pacote completo,
   `NEXUS_PG_TEST_ROOT` apontando ao laboratório, e libpq PG16 disponível ao
   psycopg. Usar o Python isolado com psycopg 3.3.6/cryptography 50.0.2.

Fonte das opções de transporte:
https://www.postgresql.org/docs/16/runtime-config-connection.html.
Fonte oficial compilada:
https://ftp.postgresql.org/pub/source/v16.15/postgresql-16.15.tar.bz2.

Este runner não integra rotas ao Render, não amplia escopos Google e não substitui
o handoff versionado da implementação. Mesmo se os 11 casos passarem em outro
executor, ainda faltarão identidade real, configurações seguras aprovadas,
OAuth/Calendar de testes e a cadeia WhatsApp/commit/resposta/recibo correlacionada.

## Correções do cenário A — 23/10/2026, 04:28 São Paulo

Os dois defeitos do cenário A foram corrigidos **somente no simulador**.
A reprodução anterior executou 32 testes focados e apresentou cinco falhas
(quatro subcasos de exames e um de seleção). Após a correção, os mesmos 32
passaram; com cinco novos testes de regressão, **37/37 passaram**.

- `whatsapp_briefing_lab.py`: respostas isoladas de presença/ausência,
  desconhecimento, reconhecimento ou números não concluem a descrição de exames.
  O estado permanece pendente, sem briefing pronto nem liberação da agenda.
  Nomes como RX e tomografia 3D são preservados; HUMANO continua disponível.
  A regra é uma validação determinística limitada, não um classificador clínico.
- `two_tester_booking_lab.py`: cada sessão guarda os IDs dos horários na ordem
  do menu apresentado. A reserva de outra pessoa não renumera uma escolha
  pendente. Escolher um horário ocupado devolve `slot_taken` com menu atualizado,
  sem proposta/reserva implícita; uma nova escolha e CONFIRMAR são necessários.
  VOLTAR ou begin em fase de escolha atualizam explicitamente o menu.
- Testes existentes mantidos. Novos casos verificam opção 2 estável quando a
  opção 1 é reservada, atualização/replay de menu sem efeito extra, atualização
  explícita de opções, variantes acentuadas/pontuadas/números e pausa humana.

Comando na cópia isolada do HEAD 154d07f, contendo as quatro suítes focadas:
`python3 -m unittest discover -s tests -v`.
São 11 testes de briefing + 9 de booking + 4 familiares + 13 de aceite Morpheus.
A CI completa desta alteração será registrada no corpo do PR #59.

Não houve alteração nos módulos OAuth/PG/Calendar reservados, no webhook Meta,
no deploy Render ou no PR #39. A concorrência verificada continua em memória,
com lock local; o identificador de mensagem é fictício. Reordenação de mensagens
ou correlação de menus no transporte real exige o contrato próprio da integração.
Estas correções não comprovam PostgreSQL, OAuth, Google Calendar ou WhatsApp reais.

Complemento da mesma revisão: “Tenho exames”, “Sim, tenho exames”,
“Vou levar exames” e “Ainda não sei” também foram reproduzidos como respostas
genéricas e passaram a manter a coleta pendente. A normalização considera
pontuação interna e acentos, preservando os nomes efetivamente informados.
A suíte focada permanece com 37 testes aprovados; o caso existente foi ampliado.
