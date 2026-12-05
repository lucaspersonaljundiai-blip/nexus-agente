# Spec: fila de espera continua elegível quando a leitura da Agenda falha

- Status: rascunho (aguarda aprovação do Lucas)
- Aprovada por / data:
- PR: #361 (base `review/v8-consolidated-release-20261204`), apontamento de revisão do #343

## Contexto
Quando um horário é liberado (cancelamento verificado), o `SlotWaitlist.tick()` em
`scripts/v8_slot_waitlist.py` oferece o horário ao primeiro paciente elegível da fila.
No código da base, o registro durável de tentativa (`MessageReview.begin`, tabela
`v8_attendance_attempt`) era gravado **antes** de ler a disponibilidade na Agenda.
Se essa leitura falhasse (status diferente de `AVAILABLE`), o `tick()` saía com 0 sem
apagar a tentativa. No reinício, `recover_orphans()` tratava a tentativa como órfã e
punha o paciente em revisão privada; como a fila congela o grupo quando há qualquer
paciente bloqueado, **a fila inteira parava** por causa de uma falha só de leitura.

A leitura de disponibilidade não tem efeito externo. Só a gravação da oferta exclusiva
(`commit_transition`) precisa do registro de tentativa antes.

## Comportamento esperado
1. A leitura de disponibilidade acontece sem registro de tentativa.
2. Se a Agenda não responder `AVAILABLE`, nada durável é gravado para o paciente; o
   próximo ciclo (inclusive depois de reiniciar) tenta de novo com o mesmo paciente.
3. Se a Agenda responder, mas o horário não estiver na lista, o ciclo para sem tentativa
   pendente (antes havia `begin` + `finish`; agora nenhum dos dois).
4. Com a Agenda confirmando o horário, a tentativa é gravada e confirmada (COMMIT
   síncrono) **antes** de `commit_transition` gravar a oferta, sob os mesmos locks
   (serialização da revisão, líder da sessão, lock do recurso).
5. Gravação de oferta com resultado incerto continua deixando a tentativa pendente →
   paciente em revisão e grupo congelado até reconciliação (comportamento inalterado).
6. Uma única oferta por liberação (FIFO/prioridade inalterados).

## Fora de escopo (o que NÃO pode mudar)
- Fluxos já provados: BOOKED 19/11 e 02/12; sessão protegida `v8s-solo-20261119-a`.
- Ordem da fila (prioridade clínica, urgência revisada, FIFO), locks e tabelas.
- Nenhuma migração, nenhuma flag nova, nenhuma escrita na Agenda, nenhum envio.
- `tests/test_v8_state_contract.py` e o modelo TLA+.

## Riscos
- Janela entre a leitura e a gravação: a Agenda pode mudar nesse intervalo. Não é risco
  novo: a ordem leitura→oferta já existia; os locks e o `expected_revision` continuam.
- Exceção lançada pela leitura (em vez de status de erro): sai antes do `begin`, então
  também não deixa tentativa órfã.
- Se `begin` falhar (retorna `None`), o ciclo para sem oferta, como antes.

## Critérios de aceite
- [x] C1 (itens 1–2): leitura com status de erro não deixa tentativa nem bloqueio; após
  reinício + `recover_orphans()`, o paciente B segue `NEEDS_OFFER`, recebe a oferta no
  próximo ciclo e C segue esperando; só uma linha em `v8_slot_waitlist_offers` →
  `test_waitlist_retries_calendar_read_failure_without_holding_cohort` (falha na base,
  passa no PR).
- [x] C2 (item 5): oferta com COMMIT incerto mantém paciente retido e sem nova oferta →
  `test_waitlist_uncertain_commit_holds_patient_and_does_not_reoffer` (já existia).
- [x] C3 (item 6): FIFO, exclusividade e reinício sem notificação dupla →
  `test_freed_slot_fifo_exclusive_offer_and_restart_never_double_notifies`,
  `test_waitlist_dispatch_priority_contention_real_locks` (já existiam).
- [x] C4: contrato congelado → `tests/test_v8_state_contract.py`.
- [x] C5: o teste novo está na lista obrigatória do CI
  (`.github/workflows/v8-infrastructure-concurrency.yml`), sem pulos.

## Plano de teste
- Local: `tests/test_v8_slot_waitlist_pg.py` + `tests/test_v8_state_contract.py` em
  Postgres 16 descartável com as migrações do CI.
- Vermelho antes: o teste C1 com `scripts/v8_slot_waitlist.py` da base deve falhar.
- CI no SHA exato do PR: `v8-infrastructure-concurrency` e `tlc`.
- Ensaio 4a: worker da fila com o papel de runtime (só grants de produção), Agenda e Meta
  falsas, números fictícios: falha de leitura → reinício → oferta única. Feito em 05/12, PASS
  (ver abaixo).
- Revisão independente 4b (pacote Reversa), quando disponível.

## Ensaio 4a (05/12/2026, SHA c401638, ambiente local descartável)
Montagem: Postgres 16 local com TLS + SCRAM; banco `nexus_whatsapp_inbox_teste` com dono
`nexus_inbox_teste` **sem superusuário** (aplicou as 9 migrações do CI + `v8_booking_changes.sql`).
O worker da fila em produção usa a conexão do dono (`owner_connection` em
`scripts/v8_multi_worker.py`), não o papel `nexus_v6_runtime` (que é do receptor; o receptor não
muda neste PR). Por isso o ensaio usa o próprio `owner_connection` real (aprovou o DSN, TLS e a
identidade) e confere em cada boot que o papel é `nexus_inbox_teste` com `rolsuper=false`.
Cenário (dados fictícios, montado pelo arnês do `test_v8_slot_waitlist_pg`, também conectado como
o dono sem superusuário): A reservou e cancelou (cancelamento verificado), B e C esperam na fila.
Cada fase é **um processo novo** (= reinício) com `V8SessionStore`, `MessageReview`
(`recover_orphans` no boot), `NativeCalendarLock` e `SlotWaitlist` montados como no worker
multipaciente; Agenda falsa, sem rede; nenhum envio (o `tick` só grava a oferta).

Resultados no código do PR:
- PASS boot 1, Agenda falha: 2 ticks = 0; nenhuma tentativa pendente; B e C não bloqueados.
- PASS boot 2 (reinício), Agenda ainda falha: igual; fila não congela.
- PASS boot 3 (reinício), Agenda volta: tick = 1 e depois 0; uma linha em
  `v8_slot_waitlist_offers` (só B); B `OFFERED`, C `NEEDS_OFFER`; 0 tentativas pendentes.
- PASS boot 4 (reinício): ticks = 0, 0 leituras da Agenda, nenhuma oferta nova.

Contraste com o código da base (133cef5), mesmo roteiro:
- boot 1: a tentativa fica pendente e B fica bloqueado; do boot 2 em diante a Agenda nem é mais
  lida, e **mesmo com a Agenda de volta (boots 3 e 4) nenhuma oferta sai**: a fila fica parada.
  Confirma o defeito descrito no Contexto.

NÃO TESTADO: processo inteiro `scripts.v8_session_worker` em modo multipaciente (exige
credenciais Meta/Google reais) e o envio da oferta ao paciente (feito depois pelo coordenador
de sessão, inalterado neste PR).

## Plano de rollback
Redeploy do SHA anterior. Não há migração nem flag; o código volta a gravar a tentativa
antes da leitura (comportamento antigo, que só pode congelar a fila, nunca duplicar oferta).
