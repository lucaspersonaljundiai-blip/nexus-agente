# Assistente NEXUS — Recuperação durável de gravação interrompida

**Data:** 20 de outubro de 2026  
**Base:** `Assistente_NEXUS_Reconciliacao_CAS_881_Testes_2026-10-20.zip`  
**Situação:** simulação local, dados 100% fictícios; não implantado.

## O que foi realmente implementado

- `nexus_adaptacao/calendar_saga.py`: journal SQLite de comandos imutáveis com `request_id` por clínica, fingerprint do pedido, bloqueio persistente por evento e estados `pending`, `external_applied`, `committed`, `review_required`.
- Persistência da intenção **antes** da chamada ao provedor de calendário fictício. Repetições usam a mesma chave derivada de clínica/pedido: o mock confirma apenas uma escrita externa após queda ou perda de resposta.
- Atualização do espelho local, transição a `committed` e liberação do bloqueio numa **única transação local**, com reversão em falha simulada. Os commits do calendário mock e do banco local continuam independentes.
- Verificação **adicional** do estado externo antes da confirmação do espelho: se evento foi deslocado, cancelado, removido ou teve versão alterada, a saga entra em `review_required` e conserva o bloqueio. Essa leitura não oferece atomicidade contra mudanças futuras.
- Bloqueio de conflito entre solicitações do mesmo evento, rejeição de reuso de request ID com conteúdo distinto, validação de versão do espelho, segregação por clínica e permissões locais de arquivo SQLite restritas em POSIX.
- Recuperação explícita após reinicialização em lote; interrupções simularam falha antes da chamada externa, depois do commit externo, depois do recibo e antes do commit local.
- Testes de concorrência, timeout antes/depois do commit, indisponibilidade de leitura, drift externo, execução paralela, 60 operações escalonadas com reinicialização e 24 operações de clínicas fictícias independentes.

## Validação final

| Suíte | Anterior | Atual | Situação |
|---|---:|---:|---|
| Histórica | 231 | 231 | Aprovada |
| Atual | 650 | 709 | Aprovada |
| **Total** | **881** | **940** | **Aprovado** |

Comando executado: `python run_tests.py`. A validação rodou as duas suítes separadas: **231 + 709 = 940**, todas aprovadas. Há `ResourceWarning` de conexões abertas em partes legadas da suíte, que não causaram falha, mas precisam de uma revisão futura; não foram escondidos ou classificados como corrigidos.

`python demo_calendar_saga.py` comprovou:

1. Commit fictício externo → falha antes do recibo local → reinício → consulta idempotente → espelho local atualizado **sem duplicar** a escrita simulada.
2. Commit fictício externo → alteração externa do evento antes da atualização local → `review_required`, **sem falsa confirmação local**.

## O que ainda NÃO está pronto

- Este é um módulo paralelo demonstrativo, não uma confirmação do serviço `SchedulingService` / `DurableAgenda` de pacientes. Falta ligar as operações ao fluxo verdadeiro de oferta, aceite, consulta, cancelamento e cascata.
- `SQLiteMockCalendar` é o único provedor permitido pelo módulo: **não foi executado OAuth nem qualquer escrita/consulta na API Google Calendar real**. O Google pode não oferecer a mesma semântica de revisão e idempotência do mock.
- Confirmação externa + registro local **não formam uma transação atômica**. Mesmo após consultar o calendário, o evento pode mudar antes ou depois do commit local. Para produção são necessários reconciliação contínua, fluxo de divergências com aprovação humana, política de reservas/compensações, autenticação, consentimento, controle de acesso, backup e monitoramento.
- Nenhuma mensagem de paciente foi enviada. Nenhum dado pessoal/diagnóstico foi usado. Nenhum evento real foi criado, alterado ou cancelado. O projeto NÁUTILOS permaneceu intocado.

## Prioridade seguinte

Vincular a máquina de estados à operação de agendamento local de maneira que **aceite ≠ confirmação definitiva até a prova do calendário**, e preparar adaptador Google **exclusivamente em leitura/testes autorizados**, com auditoria de erros e manutenção das 940 verificações.
