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
- [ ] Ensaio 4a com entrada real e Postgres com só os grants de produção.
- [ ] Revisão independente 4b.
- [ ] Reteste no WhatsApp com o titular (só com autorização do Lucas, janela nova).

## Plano de teste
- `pytest tests/test_v8_contextual_text.py tests/test_v8_intake_protocol.py tests/test_v8_intake_mode.py tests/test_v8_state_contract.py`.
- CI: workflow `v8-nia-contextual-text.yml` no SHA exato do PR.
- Suíte `-k v8` sem nova falha em relação à base.
- Ensaio 4a: gunicorn real + Postgres local com papel de runtime só com os grants de `migrations/`,
  webhooks assinados de números fictícios novos com texto livre durante a etapa de exames.

## Plano de rollback
Redeploy do SHA anterior. Antes disso, conferir (somente leitura) se há intakes com a chave
`conversation`; se houver, o código antigo os rejeita na validação — tratar essas sessões de
teste como encerradas ou manter este código até elas terminarem. Nenhum dado real envolvido.
