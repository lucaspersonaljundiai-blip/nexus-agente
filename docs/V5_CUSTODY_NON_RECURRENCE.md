# Prevenção de recorrência — V5 / futuras execuções

**P0, obrigatório antes de liberar o novo executor de testes.** O fechamento de uma execução com operações não pode depender do procedimento `close_expired_unused_once`.

## Critérios de aceite

1. Expiração, STOP manual e falha do processo impedem novos START, claims, replays e novas escritas para a mesma run. A expiração não pode ser tratada como prova de `CLOSED`.
2. Execuções com operações devem entrar em estado seguro de reconciliação (`RECONCILIATION_REQUIRED` ou equivalente) e permanecer isoladas enquanto houver efeito externo incerto. Nunca apagar booking, claim, journal ou histórico para forçar fechamento.
3. Reconciliar por `run_id + operation_ref` e calendário alvo, com readback remoto pelo identificador correto (`event.id` ou `iCalUID`); resultados `UNKNOWN`, 403/5xx e buscas incompletas não permitem retry de WRITE.
4. Fechamento idempotente e atômico (CAS), com guarda contra leases em andamento, relay OFF e revalidação em nova transação. Emitir recibo de `fence CLOSED` e `relay OFF` para a mesma run.
5. V6 e futuras runs não podem reutilizar a autoridade da anterior. Só admitir nova run com exclusão mútua e isolamento técnico verificados; sem START em caso de dúvida.
6. Watchdog/rotina de recuperação deve detectar execuções expiradas, sem depender de operador humano; quando não puder fechar, gerar alerta específico e manter HOLD seguro.
7. Testes de regressão obrigatórios: run vazia, run com reserva local, Calendar confirmado, Calendar UNKNOWN, falha após COMMIT, timeout, callback tardio, duas solicitações simultâneas de fechamento, reexecução de STOP, relay ON, lease ativa, V6 concorrente.
8. Demonstrar os cenários em PostgreSQL de TESTE e integração controlada, revisão independente do Engenheiro/Guardião e evidências sanitizadas antes de implantar. Nenhum teste sintético isolado equivale à aprovação E2E.

**Estado:** critérios definidos; implementação, integração e validação pendentes. Não declarar garantia de não recorrência antes dos testes reais.
