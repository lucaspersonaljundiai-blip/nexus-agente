# NEXUS V8 — estabilização de infraestrutura e resiliência

Data: 2026-12-04. PR #332. Base work/v8-stabilization-20261119.
Escopo: Python/Gunicorn/WSGI/PostgreSQL/Render. Sem Redis/Alembic/serviço contratado. Sem merge ou deploy nesta rodada.

## Evidências executadas

| Revisão | Run GitHub Actions | Resultado |
|---|---|---|
| f2635ce7ca22cb6711295d76c43e31099765bdd3 | [47308907490](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/47308907490) | 93 testes, 11 subtestes, zero skips; 8 workflows aprovados |
| a144e64c01d1409b4700ad77f05fdae2f37f5c9d | [47309349277](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/47309349277) | 95 testes; retenção e proteção contra falsificação de tombstone |
| 8757c0d1d913e1b9db66d000486e4d30b494158f | [47309478805](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/47309478805) | 112 testes, 62 subtestes; ACK explícito 413/422 e testes WSGI |
| 812d52fdce5663431e7ec3cc17ad9713ea305e4a | [47309963810](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/47309963810) | 115 testes, 62 subtestes; DLQ e retentativas. Workflow offline cancelado nessa revisão |
| 944fe353d7e533032c9cf0b69f1264a5c26c88e8 | [47310310032](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/47310310032) | 118 testes, 62 subtestes, 1 aviso, zero skips; 8 workflows aprovados |

Última cobertura branch-aware do módulo de migração/preflight: 98% (87 statements, 24 branches). Não corresponde à cobertura global.

Trechos verificados dos logs:
```
V8_CHAOS_DB backend_terminated=1 durable_ack=1 recovered=1 duplicates=0
V8_CHAOS_DB precommit_rollback=1 redelivery=1 duplicates=0
V8_CHAOS_STOP received=3 before_stop=1 after_restart=2 lost=0
V8_RETENTION raw_duplicate_pruned=1 signed_origin_retained=1 pending_preserved=1 replay_deduped=1
V8_DLQ routing_attempts=3 persisted=1 auto_replay=0
V8_DEADLOCK sqlstate=40P01 detected=1 retried=1 unhandled=0
118 passed, 1 warning, 62 subtests passed
```

## Alterações

- Escopo de listagem e factory por clínica/calendário/telefone, com conferência do vínculo de profissional. Driver desconectado pausa o worker; sinal de stop interrompe entre unidades de trabalho sem apagar bytes persistidos.
- Receptor: POST só recebe 200 após confirmação de gravação ou replay exato. Limite 32 KiB; 413 para excesso e 422 para descarte inválido explícito. GET challenge é um fluxo distinto.
- Primeira caixa de mensagens: retentativa local durável 15/30 segundos, limite de três falhas, DLQ owner-only. Commit incerto retido sem repetição automática; registros CAPPED antigos visíveis na DLQ sem reabrir sessões expiradas.
- Retenção diária conservadora (90 dias): elimina apenas cópia redundante do corpo/assinatura da caixa inicial quando o original imutável na intake foi conferido byte a byte. Mantém chave de replay, hash, recibo e desfecho. DLQ, pendências, histórico clínico e provas imutáveis não são expurgados. Trigger rejeita criação de tombstones pelo receptor.
- Retry limitado a SQLSTATE 40P01 (três tentativas, backoff exponencial com jitter) nas transações locais selecionadas da fila. Nenhuma chamada Meta/Google é repetida por esse mecanismo.
- Preflight do banco: exige tabelas/colunas centrais, limite 32768, FK diferível de recibos, triggers de prova ativos e ACL restrita; bloqueia revisão incompatível antes de processar.

## Validação de falhas e limites

- Um deadlock verdadeiro foi provocado entre dois backends descartáveis e recuperado. O ensaio anterior de 30 conexões prova a trava comum, não o fluxo integral de cancelamento/agendamento.
- A revisão 65be0b03bd5df8c6f34b9c131f96cb3217a138f6 adiciona o teste de parada abrupta e reinício do container PostgreSQL descartável, com HTTP 503 durante a interrupção e recuperação após restart. [Run 47310671788](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/47310671788) concluiu com sucesso, 118 testes + 62 subtestes e oito workflows aprovados. Logs: `V8_CONTAINER_BEFORE durable_http_ack=1`; `V8_CONTAINER_OFFLINE http=503 false_ack=0`; `V8_CONTAINER_AFTER recovered=2 duplicates=0 lost=0`. A interrupção foi do container PostgreSQL descartável completo, por SIGKILL; não do banco hospedado no Render.
- 404 após POST ambíguo continua HOLD. Não liberar horário sem prova definitiva de ausência; ainda falta política de liberação e reaproveitamento seguro de horários cancelados/remarcados.
- DLQ ainda não tem operação de reprocessamento autorizada e auditável para toda a plataforma. Fila de vagas liberadas por cancelamento ainda não implementada. Retenção global e requisitos LGPD precisam de política aprovada; não se afirma conformidade jurídica.
- Não foram comprovadas proteção administrativa da branch, cobertura global de 85%/95% de todos os módulos críticos, integração real com provedores ou homologação comercial.

## Render (inspeção somente leitura)

Os serviços nexus-admin-terminal-temporario e nexus-v6-standby-teste estão na branch work/v8-stabilization-20261119 com autoDeploy desativado. Ambos estavam live no commit 472fc0f936a72bd525eec5c4caf14ff3630a6f7a (#329); o PR #332 não foi implantado. PostgreSQL privado com IP allowlist vazia: o conector Render recusou consulta direta. Nenhuma abertura de firewall, queda do banco hospedado, alteração de credenciais, reinício ou novo serviço foi executado.

**Homologação comercial permanece bloqueada.**
