# Sonda passiva da NIA (V8)

## Objetivo
Detectar sozinho, sem enviar nada, que a NIA parou de responder: receptor fora do ar ou dormindo, mensagem recebida que ninguem processou, resposta planejada que nao saiu.

## Criterios (todos testados em `tests/test_v8_probe.py`)
- [x] Receptor: `GET /healthz` diferente de 200, erro ou timeout vira `RECEPTOR_HEALTH` FAIL; resposta lenta (>= 5 s) so marca `cold_start_suspected`.
- [x] Entrada parada: mensagem em `v8_session_inbox` sem evento consumido ha mais de 60 s vira `STUCK_INBOX` FAIL.
- [x] Saida parada: `v8_session_outbox` em PLANNED, ATTEMPTED ou UNKNOWN ha mais de 60 s vira `STUCK_OUTBOX` FAIL.
- [x] Somente leitura: consultas agregadas (contagem e idade), sem conteudo, telefone, assinatura ou payload; conexao com `default_transaction_read_only=on`.
- [x] Nunca envia mensagem; o modulo nao tem codigo de envio (teste garante).
- [x] Falha de consulta vira achado `query_failed`, nunca excecao nem detalhe do erro.
- [ ] Execucao agendada e comentario automatico na issue #46: depende da tarefa B (monitor semanal na `main`, exige autorizacao escrita do Lucas).
- [ ] Sonda ativa (enviar mensagem de teste): NAO implementada; exige autorizacao nova do Lucas por janela e o receptor sem dormir.

## Uso manual (somente leitura)
Variaveis: `NEXUS_CATALOG_DATABASE_URL` e `NEXUS_V8_PROBE_HEALTH_URL`. Comando: `python -m scripts.v8_probe`. Saida: JSON e texto pronto para a issue; codigo de saida 0 se OK, 1 se ALERT.
