# Spec: NIA — texto livre contextual no questionário (incremento 1 do #357)

- Status: rascunho (escrita depois do código, para registrar o que o PR #358 faz)
- Aprovada por / data: pendente (Lucas)
- Issue: #357 · PR: #358 · Base: `review/v8-consolidated-release-20261204`

## Contexto
No teste de WhatsApp de 04/12 (17:29 BRT), depois da pergunta sobre exames o paciente
escreveu `Eu gosto de manhã` e a NIA não respondeu nada visível. Até aqui, texto livre
durante o questionário V2 em modo texto não gerava contexto nem resposta própria.
Este incremento faz a NIA reconhecer esse texto e responder, sem que o texto livre
ganhe poder de confirmar respostas, mudar modo ou reservar horário.

## Comportamento esperado
1. Mensagem de texto **assinada** (evento `IGNORED`, `QUERY` ou `START`, sem token de ação)
   recebida no questionário V2, modo texto, fora das etapas `WAIT_USER`, `MODE` e `COMPLETE`,
   gera um contexto `conversation = {period, reply, event_digest}` no estado do intake.
2. `period` só aceita `manha`, `tarde`, `noite` ou nulo; `reply` só aceita
   `preference`, `clarify`, `question`, `human`, `resume` ou nulo. O texto livre em si
   **não é gravado** — só essas categorias e o digest do evento.
3. Classificação (português, sem acento, sem diferenciar maiúsculas):
   - pedido de atendente/humano/recepcionista → `human`;
   - verbo de preferência (ou período sozinho) + **um** período, sem `?` e sem negação → grava o período, `preference`;
   - negação do período (`Prefiro não ir de manhã`, `Não posso ir pela manhã`) → `clarify`; se era o período gravado, apaga;
   - dois ou mais períodos, ou período com `?` → `clarify`, sem mudar o período;
   - pergunta (`?`, preço, valor, endereço) → `question`;
   - qualquer outra coisa → `resume`.
4. A próxima mensagem da NIA vem com um prefixo curto conforme `reply`
   (ex.: "Claro! Anotei sua preferência pelo período da manhã. Vamos retomar a pergunta que ficou pendente.")
   seguido da mesma pergunta pendente, com os mesmos botões.
5. A pergunta pendente continua pendente: respostas, etapa e modo não mudam. Confirmação
   de exames e de reserva continua exigindo o botão explícito.
6. Ao responder com botão, o `reply` volta a nulo e o `period` gravado continua.
7. O store recusa (`context_cannot_change_questionnaire`) qualquer evento de contexto que mude
   algo além de `conversation`/`last_user_at`, ou cujo digest não seja o do evento no inbox;
   recusa (`context_requires_signed_text`) mudança de contexto vinda de evento que não é texto.
8. Eventos históricos (`TEXT_CONTEXT`, sem a regra nova de negação) continuam sendo
   reproduzidos com a regra antiga (`negation_v2=False`), para que a trilha de evidência
   antiga continue verificável. Eventos novos são `TEXT_CONTEXT_V2`.

## Fora de escopo (o que NÃO pode mudar)
- Filtrar a oferta de horários pelo período (fica para incremento seguinte do #357).
- Áudio transcrito, modo voz (`NEXUS_V8_INTAKE_MODE_ENABLED` continua desligado), encaminhar a humano de verdade,
  lotes de mensagens, reentrega, prova de entrega no WhatsApp.
- Responder preço/endereço (não há fonte configurada; a NIA diz que não sabe com segurança).
- Fases da sessão e timestamps canônicos (`tests/test_v8_state_contract.py`), modelo TLA+ em `tla/`.
- Fluxos já provados: BOOKED 19/11 e 02/12; sessão protegida `v8s-solo-20261119-a`.

## Riscos
- **Sem flag**: o worker chama `apply_input(..., contextual=True)` fixo. Assim que o PR entrar
  em produção, o comportamento novo vale para toda sessão V2 em modo texto. A regra do projeto
  pede comportamento arriscado atrás de flag desligada por padrão. **Decisão do Lucas:**
  aceitar assim (o texto livre não tem autoridade de escrita) ou pedir uma flag
  `NEXUS_V8_CONTEXTUAL_TEXT_ENABLED` desligada por padrão.
- Classificação por palavras-chave: frases fora do padrão caem em `resume` (resposta genérica,
  mas nunca silêncio). Falso `preference` só grava um período; não confirma nada.
- Estados gravados com a chave `conversation` não são lidos por um código anterior
  (`validate_state` antigo exige o conjunto exato de chaves). Rollback com intakes já
  gravados com contexto exige cuidado (ver rollback).
- Hashes de fonte mudam: o manifesto congelado só pode ser atualizado após revisão independente.

## Critérios de aceite
- [x] Caso exato: `Eu gosto de manhã` durante confirmação de exames → prefixo de preferência, `period=manha`, etapa e respostas iguais, botão ainda exigido
  (`test_morning_during_exam_confirmation_and_explicit_button_still_required`).
- [x] Correção e ambiguidade: `Não vou levar exames, prefiro terça de manhã` grava só a manhã (o "não vou levar exames" **não** vira resposta: o botão continua exigido; o dia da semana ainda não é extraído); `Na verdade prefiro à tarde` substitui; `manhã ou tarde?` e pergunta desconhecida não inferem resposta
  (`test_correction_ambiguity_and_unknown_question_do_not_infer_answers`).
- [x] Negação apaga a preferência igual e mantém a revisão pendente
  (`test_rejected_period_clears_matching_preference_and_preserves_pending_review`).
- [x] Evento antigo `TEXT_CONTEXT` reproduz com a regra antiga (`test_legacy_context_event_can_still_be_reduced_with_its_original_rules`).
- [x] Assinatura inválida, replay antigo e áudio mantêm o comportamento anterior (`test_bad_signature_legacy_replay_and_audio_preserve_old_behavior`).
- [x] Store recusa contexto que muda resposta ou aponta outro evento (`test_store_denies_context_with_answer_change_or_unrelated_evidence`).
- [x] Ensaio 4a com entrada real e Postgres com só os grants de produção — 05/12 achado bloqueante (V1 sem resposta); 06/12 candidato 9cae180 PASS; 06/12 código 4a7bbf9 liga/desliga PASS (ver "Ensaio 4a liga/desliga"); 06/12 roteiro assertivo com reentrega e isolamento PASS (ver "Ensaio 4a assertivo").
- [ ] Revisão independente 4b — BLOQUEADO: pacote Reversa ausente no ambiente do loop.
- [ ] Reteste no WhatsApp com o titular (só com autorização do Lucas, janela nova).

## Plano de teste
- `pytest tests/test_v8_contextual_text.py tests/test_v8_intake_protocol.py tests/test_v8_intake_mode.py tests/test_v8_state_contract.py`.
- CI: workflow `v8-nia-contextual-text.yml` no SHA exato do PR.
- Suíte `-k v8` sem nova falha em relação à base.
- Ensaio 4a: gunicorn real + Postgres local com papel de runtime só com os grants de `migrations/`,
  webhooks assinados de números fictícios novos com texto livre durante a etapa de exames.

## Ensaio 4a (05/12/2026, SHA fe966be, ambiente local descartável)
Montagem: Postgres 16 local com TLS e SCRAM; dono `nexus_inbox_teste` **sem superusuário** aplicou
as mesmas migrações do CI + `review/nexus-v6-write-isolation/SCHEMA_REVIEW_ONLY.sql`; receptor real
(`gunicorn scripts.v7_meta_host_wsgi:application`, 1 worker, 2 threads) conectado como `nexus_v6_runtime`
(LOGIN, NOINHERIT, só os grants das migrações, aprovado por `connect_v6_write`); worker com
`owner_connection` real, `UnroutedDrain` + `MultiWorker` + `FreshIntakeCoordinator`. Envio Meta e
Agenda substituídos por falsos (sem rede). Três números fictícios. O processo do worker
(`scripts.v8_session_worker`) não foi iniciado inteiro: ele exige credenciais Meta/Google.

Resultados:
- PASS receptor: 200 para webhooks assinados; 403 para assinatura falsa (estado não mudou);
  papel de runtime **não** consegue `UPDATE` em `v8_intake_states` (InsufficientPrivilege).
- PASS mecânica V2 modo texto (atendimento preparado em V2 direto no store): `Eu gosto de manhã`
  → `preference/manha`; `Não posso ir pela manhã` → `clarify` e período apagado; pergunta de valor
  → `question`; pedir atendente → `human`; `blz` → `resume`. Em todos: etapa e respostas iguais,
  mensagem nova com o prefixo certo, evento `TEXT_CONTEXT_V2`. Durante a confirmação de exames
  (o caso do teste de 04/12) o prefixo veio antes da mesma pergunta e o botão continuou exigido.
  Botão zera `reply` e mantém `period`. Texto livre não aparece no estado gravado. Nenhuma mensagem
  foi para o número do profissional nem para outro paciente.
- PASS replay: com o questionário completo, `verify_intake_evidence` aceita os 6 eventos
  `TEXT_CONTEXT_V2` (desligando só a checagem do áudio de abertura, que o ensaio não tinha) e
  recusa um evento de contexto adulterado.
- **ACHADO 1 (bloqueante para o objetivo do #357):** no modo multipaciente, `V8MultiIngress._open_intake`
  abre o atendimento com `protocol_version=1` (padrão de `prepare_once`), e o V2 só é preparado com
  `NEXUS_V8_INTAKE_MODE_ENABLED=YES` (que deve ficar desligado) e exige o coordenador de mídia/áudio.
  Resultado medido: paciente V1 que escreve `Eu gosto de manhã` no meio do questionário recebe
  **zero mensagens** (evento `INPUT_QUERY`, estado igual). Ou seja, com a configuração permitida
  hoje, este PR não muda nada do que o paciente vê.
- **ACHADO 2 (já existia, fora deste PR):** primeira mensagem `Oi, quero agendar` (não é saudação
  exata) abre o atendimento, mas fica em `WAIT_USER` com **zero mensagens** (`INPUT_QUERY`).
  Só `Oi`, `Olá`, `agendar` etc. exatos iniciam o questionário.
- Decisão necessária do Lucas: estender o texto contextual ao questionário V1 (e responder à
  primeira mensagem não exata), ou manter este PR só para V2 e abrir outro item.

## Ensaio 4a do candidato combinado (06/12/2026, SHA 9cae180, PR #366, ambiente local descartável)
Montagem igual à de 05/12: Postgres 16 local com TLS e SCRAM, banco `nexus_whatsapp_inbox_teste`;
dono `nexus_inbox_teste` **sem superusuário** aplicou as migrações do CI de infraestrutura +
`SCHEMA_REVIEW_ONLY.sql`; o portão `v7_runtime_grants_allowed` aceitou os grants do papel de runtime.
Receptor real (`gunicorn==26.2.0 scripts.v7_meta_host_wsgi:application`, 1 worker, 2 threads,
modo multipaciente) conectado como `nexus_v6_runtime` por `connect_v6_write`. Worker com conexão
de dono: `UnroutedDrain` + `MultiWorker` + `FreshIntakeCoordinator` (atendimentos abrem em V1).
Envio Meta e Agenda falsos (sem rede). Cinco números fictícios. Roteiro: `docs/evidence/ensaio4a_366_20261206.py`.

Resultados:
- PASS receptor: 200 para webhooks assinados; 403 para assinatura falsa (nada aberto);
  runtime **não** consegue `UPDATE` em `v8_intake_states` (InsufficientPrivilege).
- PASS abertura composta (#365): `Oi, quero agendar` e `Bom dia, gostaria de marcar uma consulta`
  abrem o questionário e recebem a primeira pergunta (evento `INPUT_START`).
- PASS texto livre em V1 (#364): `Eu gosto de manhã` no meio do questionário → 1 mensagem
  ("Anotei sua preferência pelo período da manhã. Vamos retomar a pergunta…") + a mesma pergunta;
  etapa e respostas iguais; evento `TEXT_CONTEXT_V1`. `Quanto custa a consulta?` → `question`.
  `prefiro à tarde` → período `tarde`, depois o botão segue normal.
- PASS replay: paciente que fez texto livre e respondeu tudo por botão foi promovido a sessão
  (`verify_intake_evidence` aceitou `TEXT_CONTEXT_V1`) e chegou a `OFFERED`.
- PASS isolamento: mensagens só para o próprio paciente; nada para o número do profissional.
- Observação (fora deste PR): `Oi, não quero agendar` abre o atendimento em `WAIT_USER` com
  zero mensagens (negação fica fora do padrão de abertura, como o #365 pretende), ou seja, silêncio.

### Ensaio de rollback (mesmo banco, código do #358 = 8b74e16)
- Atendimentos **sem** contexto (em `WAIT_USER`) e um novo paciente aberto já no código antigo: seguem normais.
- Sessão já promovida (`OFFERED`): seguiu sem alerta.
- **FAIL (esperado pelo parecer Codex):** os 2 atendimentos que estavam no meio do questionário
  com `conversation` em V1 vão para revisão privada (`HOLD_PRIVATE_REVIEW`, PermissionError /
  SessionHalted) e o paciente que toca o próximo botão recebe **zero mensagens**. Não houve queda
  do worker nem mensagem cruzada.
- Voltando ao candidato: um desses atendimentos andou uma etapa e mandou 1 mensagem, depois voltou
  a ficar em revisão; o outro ficou em `INTAKE_HOLD_MESSAGE_REVIEW`. Causa não investigada.

### Ensaio 4a liga/desliga (06/12/2026, código 4a7bbf9, ambiente local descartável)
Montagem igual à anterior (Postgres 16 local, TLS + SCRAM, dono sem superusuário, só os grants das
migrações; `connect_v6_write` aceitou o papel `nexus_v6_runtime`; receptor real
`gunicorn==26.2.0 scripts.v7_meta_host_wsgi:application` como runtime, modo multipaciente; worker com
conexão de dono; envio Meta e Agenda falsos; números fictícios). Roteiro: fase `open` com o worker
**ligado** (`NEXUS_V8_NIA_V1_CONTEXT_ENABLED=YES`) e depois fase `switchoff` com o **mesmo código** e o
worker **desligado**, sobre o mesmo banco.
- Ligado: mesmos resultados do ensaio de 9cae180 (403 para assinatura falsa; `Oi, quero agendar` abre e
  recebe a 1ª pergunta; `Eu gosto de manhã` → 1 mensagem contextual, etapa e respostas iguais,
  `TEXT_CONTEXT_V1`; `Quanto custa a consulta?` → `question`; paciente A promovido a `OFFERED`;
  runtime sem `UPDATE` em `v8_intake_states`; nada para o profissional).
- **PASS rollback por interruptor:** o atendimento D, deixado no meio do questionário com
  `conversation` V1, recebe a próxima pergunta ao tocar o botão com o interruptor desligado (sem revisão),
  termina o questionário por botões, o replay é aceito e a sessão é promovida (`OFFERED`).
- PASS desligado = #358: texto livre de D (`prefiro de manhã`) não muda estado e não gera mensagem;
  `Oi, quero agendar` de paciente novo fica em `WAIT_USER` sem mensagem (`INPUT_QUERY`); `Oi` exato
  abre normalmente e recebe a 1ª pergunta. Nenhuma revisão privada no worker; mensagens só para o
  próprio paciente.
- Limite conhecido (por desenho): com o interruptor desligado, o silêncio do #358 para texto livre em V1
  continua. O objetivo do #357 só aparece com o interruptor ligado, que depende do Lucas.
- **Correção do roteiro:** o envio falso numerava `provider_id` a partir de 1 em cada processo; como
  `provider_id` é único no outbox, a 2ª fase colidia com a 1ª e a mensagem ficava `ATTEMPTED` → revisão.
  Isso explica o "andou uma etapa, mandou 1 mensagem e voltou à revisão" do ensaio anterior (causa
  antes não investigada): era do roteiro, não do código. Agora o `provider_id` leva o processo.
  O FAIL do retorno de **código** para 8b74e16 (PermissionError no código antigo) continua válido.

### Ensaio 4a assertivo (06/12/2026, código 4a7bbf9, ambiente local descartável)
Resposta ao limite apontado no parecer de 13:27Z (#348): o roteiro imprimia promoção, revisão e
isolamento sem conferir. Agora cada critério é um `check` (PASS/FAIL) e o roteiro termina com código 1
se qualquer um falhar. Novos critérios: **reentrega exata** do mesmo webhook (mesmo id, corpo e
assinatura) para abertura, texto livre e botão não gera mensagem nem revisão nova; **promoção única**
(exatamente 1 sessão por paciente, fase `OFFERED`, consultando `v8_session_sessions`); **sem revisão
privada** (nenhum resultado `HOLD`/`PRIVATE_REVIEW`/`HALT` no worker, `halted` e `pending_reviews`
vazios) e **nenhuma mensagem pela metade** (`ATTEMPTED`/`UNKNOWN`/`REJECTED` em qualquer outbox);
**isolamento** (só os pacientes fictícios esperados recebem; nada para o profissional; o envio falso
recusa destinatário diferente do dono do atendimento).
Montagem nova, igual às anteriores (Postgres 16 local, TLS + SCRAM, dono sem superusuário, só os grants
das migrações, `connect_v6_write` e `require_schema` aceitos como `nexus_v6_runtime`; receptor real
`gunicorn==26.2.0 scripts.v7_meta_host_wsgi:application`, 1 worker, 2 threads, multipaciente; Meta e
Agenda falsos, sem rede).
- PASS fase `open` (interruptor ligado): 24 de 24 critérios, código de saída 0.
- PASS fase `switchoff` (mesmo banco, interruptor desligado): 17 de 17 critérios, código de saída 0
  (D termina e é promovido uma vez; reentrega do botão sem efeito; texto livre desligado = #358;
  `Oi, quero agendar` desligado sem mensagem; `Oi` abre).
- Controle negativo: a fase `open` com o interruptor **desligado** termina com FAIL (abertura composta
  não recebe pergunta), ou seja, os critérios distinguem os dois comportamentos.
- Continua fora: CI não roda este roteiro (exige Postgres com TLS/SCRAM e receptor real); a negação
  composta (`Oi, não quero agendar`) segue em silêncio, fora deste PR.

### Ensaio 4a com contagem de atendimentos (06/12/2026, código 4a7bbf9, ambiente local descartável)
Resposta ao parecer Codex P3 sobre `0e3e5a6`: o critério "reentrega da abertura sem 2º atendimento"
só contava mensagens; um 2º registro sem envio passaria. O roteiro agora lê **todos** os atendimentos do
remetente em `v8_intake_states` (abertos ou não) e confere: exatamente 1 atendimento depois da abertura e,
depois da reentrega exata, a mesma lista com o **mesmo ID** de antes.
Montagem nova, igual às anteriores (Postgres 16 local, TLS + SCRAM, dono `nexus_inbox_teste` sem
superusuário aplicou as migrações do CI de infraestrutura + `SCHEMA_REVIEW_ONLY.sql`; `connect_v6_write` e
`require_schema` aceitos como `nexus_v6_runtime`; receptor real `gunicorn==26.2.0
scripts.v7_meta_host_wsgi:application`, 1 worker, 2 threads, multipaciente; Meta e Agenda falsos, sem rede;
números fictícios).
- PASS fase `open` (interruptor ligado): 26 de 26 critérios, código de saída 0 (inclui os 2 novos).
- PASS fase `switchoff` (mesmo banco, interruptor desligado): 17 de 17 critérios, código de saída 0.
- Conferência da consulta: ao fim, 6 atendimentos para 6 remetentes distintos no banco (1 por paciente).
- Não feito: controle negativo específico (forçar um 2º atendimento do mesmo remetente).

## Interruptor da escrita V1 e retorno compatível (06/12/2026, rodada do loop)
Problema do ensaio de rollback: voltar o **código** para o #358 deixa atendimentos V1 com
`conversation` em revisão privada e o paciente sem resposta. Solução (expandir → contrair):
- O código do candidato passa a ser a **versão de retorno**: ele sempre **lê** e **refaz o replay**
  de estado V1 com `conversation`, eventos `TEXT_CONTEXT_V1` e aberturas compostas `INPUT_START`.
- O que **escreve** coisa nova em V1 (resposta contextual do #364 e abertura composta do #365) fica
  atrás de `NEXUS_V8_NIA_V1_CONTEXT_ENABLED=YES`, **desligado por padrão** (regra 6 da skill).
  Desligado = comportamento do #358 para eventos novos (texto livre em V1 fica sem resposta, como hoje;
  `Oi, quero agendar` não abre o questionário). O V2 contextual do #358 não muda.
- O replay usa o tipo gravado no evento, não o interruptor; por isso ligar/desligar no meio de um
  atendimento não invalida o histórico.

Critérios de aceite (testes automáticos, vermelho antes e verde depois):
- CA-R1 padrão desligado mantém o #358 (`test_v1_context_switch_is_off_by_default_and_keeps_358_behavior`,
  `test_v1_context_switch_off_keeps_v1_silent_and_v2_contextual`).
- CA-R2 ida ligado → volta desligado com atendimento em andamento: sem revisão privada, o próximo botão
  recebe a pergunta seguinte, termina, replay aceito e promoção única
  (`test_rollback_by_switch_off_keeps_active_v1_context_intake_answering_and_replayable`).
- CA-R3 desligado → ligado com histórico misto: replay aceito (`test_switch_off_then_on_replays_mixed_history`).

## Plano de rollback
1. Retorno normal: desligar `NEXUS_V8_NIA_V1_CONTEXT_ENABLED` (o Lucas, na Render) e reiniciar o worker,
   **mantendo este código**. Atendimentos em andamento continuam.
2. Retorno de código para o #358 ou anterior: **só sem atendimento V1/V2 em andamento com a chave
   `conversation`** e sem atendimento aberto por `INPUT_START` composto ainda não promovido
   (conferir somente leitura antes). O ensaio de 06/12 mostrou que o código antigo põe esses
   atendimentos em revisão e o paciente fica sem resposta. Nenhum dado real envolvido.
