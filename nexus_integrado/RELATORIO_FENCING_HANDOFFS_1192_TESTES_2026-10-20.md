# NEXUS — Relatório técnico: interrupção segura de handoffs

**20/10/2026 — demonstrador LOCAL, dados simulados.**

## Base mantida

- Base anterior: `Assistente_NEXUS_Revalidacao_Retomada_1169_Testes_2026-10-20.zip`.
- Esta etapa adiciona 23 testes sem retirar nenhuma suíte histórica, e não exige novo serviço ou credenciais externas.
- Novos testes: pausa atômica de handoff com lease; token antigo negado após retomada; sobrevivência a reinício/expiração; filas ainda não retiradas preservadas; clínica isolada; permissões administrativas; descarte explícito e idempotente; reversão transacional forçada; concorrência; rotas localhost; preflight com consentimento revogado, token falso, lease vencido, atendimento pausado e handoff já concluído.

## Testes realmente executados

| Conjunto | Testes | Resultado |
|---|---:|---|
| Históricos | 231 | OK |
| Atuais 1 | 340 | OK |
| Atuais 2 | 197 | OK |
| Atuais 3 | 181 | OK |
| Atuais 4 (inclui os novos) | 243 | OK |
| **Total** | **1.192** | **OK** |

As saídas completas estão resumidas em `EVIDENCIAS_FENCING_HANDOFFS_1192.json` e foram verificadas localmente. Simulação reproduzível em `demo_pause_handoff_fencing.py` e saída `DEMO_FENCING_PAUSA_2026-10-20.json`.

## Novos caminhos

- `nexus_adaptacao/operational_safety.py`: quarentena no episódio de pausa; lista de handoffs aguardando revisão; descarte administrativo explícito.
- `nexus_adaptacao/cascade_outbox.py`: validação local de lease imediatamente antes do transporte.
- `nexus_adaptacao/cascade.py`: preflight protegido pela transação SQLite.
- `nexus_adaptacao/integrity.py`: novos estados de fila aceitos e auditados.
- `nexus_adaptacao/scheduling_service.py` e `scheduling_server.py`: comandos/rotas de acesso local.
- `tests/test_pause_handoff_fencing.py`: 23 testes novos.

## O que continua pendente

1. **Não existe Google Agenda real ou WhatsApp real conectado à aplicação.**
2. **Não existe garantia de bloqueio distribuído:** um serviço já em voo pode ter enviado mensagem antes da pausa. A preflight não é uma operação atômica com o provedor externo.
3. Precisa de credenciais reais por clínica, autenticação e autorização de produção, proteção de dados LGPD, segurança de infraestrutura, filas/serviços separados, monitoramento, backup/restauração e prova de reconciliação pós-falha.
4. Nesta etapa não se implementou retentativa automática de mensagens de entrega incerta; sua reemissão dependerá de um procedimento futuro que verifique a não entrega no provedor.
5. As advertências históricas de conexões SQLite permanecem uma dívida técnica; não foram incluídas como falhas de asserções.

**NÁUTILOS permanece separado e intocado.**
