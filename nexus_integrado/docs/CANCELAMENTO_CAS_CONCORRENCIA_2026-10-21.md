# NEXUS — Segurança concorrente de cancelamento antes da escrita

**Data:** 21/10/2026. Projeto Assistente NEXUS para Clínicas de Atendimento Especializado, candidato consolidado PR #25 (**draft**).

## Risco corrigido nesta rodada

O motor `SQLiteMockCalendar.change` já verificava versão CAS, profissional, unidade e idempotência em transação SQLite. Contudo, para a operação `cancel`, não exigia que o intervalo `start/end` da requisição coincidisse com o intervalo ainda ativo do evento original. Isso significava que um cancelamento com ID e versão corretos mas horário incorreto podia ser executado pelo **provedor fictício**, sendo percebido como divergência apenas na inspeção posterior da saga. A proteção posterior era conservadora, mas tardia.

## Dupla verificação antes de operação destrutiva

**1. `calendar_saga.CalendarSaga.prepare`** agora compara `command.start/end.isoformat()` com `saga_mirrors.starts/ends` (além de versão, profissional e unidade), somente para `cancel`, dentro da transação de preparação. Se não corresponder, nenhuma intenção nova é persistida e nenhuma operação externa é executada.

**2. `mock_calendar_writer.SQLiteMockCalendar.change`** verifica, dentro do mesmo `BEGIN IMMEDIATE` que serializa a escrita e a revisão, o início e o fim originais armazenados, antes de incrementar versão ou marcar `active=0`. Recusa cancelamento com horário alterado e conserva o evento original.

A comparação textual ISO exata é deliberadamente conservadora: uma representação de fuso diferente, mesmo que represente o mesmo instante, deve ser reemitida com os identificadores e coordenadas temporais do evento armazenado. Movimentações legítimas usam `move`, que recebe novo intervalo e segue sua própria validação.

## Testes novos / regressão

- `tests/test_mock_calendar_writer.py`: **9 testes** de início/fim falsos, alteração de fuso, recusa sem alterar versão, reaproveitamento seguro após falha, mudança de evento, corrida `move` vs. `cancel`, 8 cancelamentos concorrentes com IDs diferentes, e reenvio do mesmo ID com resposta idempotente. Nunca dois vencedores no mesmo intervalo.
- `tests/test_calendar_saga.py`: **7 testes** contra preparação de cancelamento antigo/incorreto, cancelamento após evento movido, mudança externa durante preparação, restabelecimento de operação depois de interrupção simulada, comparação de fuso e prova de que falha não cria operação destrutiva.
- Dois testes de divergência externa anteriores foram atualizados para aplicar cancelamentos com o **intervalo real do evento**, preservando a simulação de alteração por terceiro sem contornar a nova barreira.

## Como afeta as seis frentes

1. **Segurança:** rejeição de operações destrutivas com dados antigos, com atomicidade local.
2. **Agenda e preenchimento de vagas:** horário não pode ser liberado com cancelamento do evento errado, e só aparece para ofertas após confirmação durável.
3. **Integrações:** validações servem de modelo para futura operação Google; **não** garantem escrita CAS no Google e não representam OAuth ou eventos reais.
4. **Cobrança e custos:** cancelamentos rejeitados não produzem automaticamente paciente faturável nem acionam mensagem de recuperação.
5. **Captação comercial:** demonstrações não podem alegar recuperação de vaga sem evento efetivamente validado.
6. **Experiência paciente/profissional:** o paciente ainda precisa fazer a escolha e a confirmação explícita, e o briefing médico permanece restrito a três informações.

**Importante:** os bancos SQLite da simulação não são um serviço distribuído real. Mesmo com CAS local, produção depende de controle de concorrência/idempotência no fornecedor, proteção por clínica, tolerância a falhas e aprovação humana. Nenhuma agenda Google, WhatsApp, faturamento, serviço Render ou NÁUTILOS foi alterado.

Evidência de regressão: consultar o GitHub Actions do commit final do PR #25.
