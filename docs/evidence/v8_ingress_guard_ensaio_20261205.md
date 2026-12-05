# Ensaio 4a — guarda de ingresso V8 (#350), 05/12/2026

Ponto de entrada real (`gunicorn scripts.v7_meta_host_wsgi:application --workers 1 --threads 2 --timeout 30`), local, segredos descartáveis, banco inexistente (`127.0.0.1:1`), remetente fictício 5511900000001. Sem rede externa, Meta, Render ou PostgreSQL real.

Carga: 300 POSTs com assinatura inválida + 35 mensagens válidas assinadas do mesmo remetente.

| Flag | Inválidos | Válidos | Linhas de log |
|---|---|---|---|
| desligada (`NO`) | 300 × 503 NOT_COMMITTED (factory quebrada por env incompleto responde antes da assinatura) | 35 × 503 | 335 |
| ligada (`YES`) | 300 × 403 DENIED, 0 chamadas a factory | 30 × 503 (sem banco) + 5 × 503 com `Retry-After: 60` (limite por remetente) | 45 (10 DENIED_AUTH + 30 erro sem banco + 5 RATE_LIMITED_SENDER) |

Tracebacks: 0 nos dois casos. Logs só com códigos fixos.
Não testado aqui: Postgres local com grants de produção (a mudança não toca SQL; os testes de store não mudam).
