# Spec: agendamento V8 (fluxo provado em 19/11 e 02/12/2026)

- Status: implementada (comportamento congelado, não é proposta de mudança)
- Aprovada por / data: pendente, Lucas

## Contexto
O paciente pede "agendar" pelo WhatsApp; a NIA conduz a conversa, oferece horários, o profissional aprova por botão e o evento entra no Google Calendar. Provado de ponta a ponta com dados fictícios: BOOKED em 19/11 e em 02/12/2026.

## Comportamento esperado (fases da sessão)
NEEDS_OFFER, OFFERED, SELECTED, AWAITING_PROFESSIONAL, APPROVED, BOOKING, BOOKED. Desvios permitidos: NEEDS_REOFFER, HOLD, EXPIRED.
- Só se chega a BOOKED vindo de BOOKING; só se chega a BOOKING vindo de APPROVED; só se chega a APPROVED vindo de AWAITING_PROFESSIONAL.
- BOOKED, HOLD e EXPIRED são finais: não saem.
- A escrita no calendário só ocorre com janela de escrita aberta e política administrativa válida (<=24 h).
- A renovação da credencial de escrita só acontece depois do vencimento do token mais 2 minutos (WAIT_FOR_TOKEN_EXPIRY é espera normal).
- Ao confirmar: claim de agendamento CONFIRMED com event_id, janelas de escrita fecham sozinhas, revisão da política avança.
- Horários de estado são UTC canônico (`+00:00`), nunca `Z`.

## Fora de escopo (não pode mudar)
Voz/modo completo (desligado), cancelar e remarcar (ainda não testados), dados reais, gasto novo, abertura de rede do banco.

## Riscos
Clique duplo e concorrência não testados em produção; briefing T-10 não testado; evento no Google Calendar só verificado no banco.

## Critérios de aceite
- [x] Transições de fase e estados finais (tests/test_v8_state_contract.py, tla/V8Session.tla).
- [x] Timestamps canônicos aceitos e outros recusados (Hypothesis).
- [x] Clique duplo não cria dois eventos, em testes automatizados: `test_cas_race_commits_one_revision_and_exact_event_replay_is_idempotent` e `test_raw_inbox_is_idempotent_immutable_and_consumed_by_one_transition` (tests/test_v8_session_store.py); `test_initial_query_and_duplicate_do_not_start_work_in_current_or_later_ticks` (tests/test_v8_session_worker.py); `test_replayed_start_never_executes_and_still_stops` (tests/test_v8_session_calendar.py). Falta provar com duas mensagens reais no WhatsApp.
- [ ] Cancelar e remarcar após BOOKED. Código e 20 casos PostgreSQL descartáveis passam no CI; texto livre corrigido no PR #310. Falta o teste ao vivo (aguarda receptor em plano que não durma).
- [ ] Briefing T-10.

## Plano de teste
Contrato no CI a cada PR e semanal; reteste ponta a ponta no WhatsApp só com autorização exata do Lucas por janela de escrita.

## Plano de rollback
Redeploy do SHA anterior pelo painel da Render; flags de efeito externo voltam a desligadas.
