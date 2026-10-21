# NEXUS — Tipagem financeira defensiva em planos simulados

**Data:** 21/10/2026. Escopo: PR #25 (**draft**, pré-piloto offline).

## Problema de risco

Em Python, `Decimal(True) == Decimal("1")` e `Decimal(False) == Decimal("0")`. Um valor booleano indevidamente injetado no campo de preço de assinatura ou excedente poderia ser tratado como quantia monetária. O mesmo ocorreria com `base_discount=True`, transformando o desconto base em 100%; `observation=1` poderia ativar indevidamente o **mês gratuito de observação**.

Nenhum dos valores da tabela de hipóteses foi alterado. O objetivo é evitar **coerções silenciosas em condições comerciais** e sinalizar configuração inválida antes de persistir um contrato mensal fictício.

## Alterações

- `billing._price`: rejeita `True`/`False` antes da conversão monetária, tanto para assinatura quanto para excedente por paciente.
- `billing.quote`: rejeita descontos booleanos e exige `observation` com tipo **exatamente** `bool`.
- `BillingLedger.lock_month`: reaproveita a validação de `quote` antes de armazenar as condições no SQLite; entradas inválidas não alteram o mês.
- `suggest_plan`: chamadas com desconto booleano são recusadas por meio de `quote`; sugestão continua sendo hipótese comercial, nunca troca automática de contrato.
- `tests/test_billing_boolean_financial_guard.py`: **14 testes** de rejeição, manutenção de desconto `Decimal`, observação explícita, impossibilidade de mutação contratual e ausência de fatura real.

## Regra comercial preservada

O usuário comercial do NEXUS contrata **um plano por clínica**, com franquia e excedente por **paciente único atendido pelo assistente no mês**, inclusive quando a conversa não termina em agendamento. Isso **não significa apenas pacientes que compareceram fisicamente à consulta**. O mecanismo offline `BillingLedger` registra no máximo uma unidade por paciente e mês **a partir de resposta de serviço elegível com entrega atestada**; não contabiliza mero recebimento de mensagem, tentativa de oferta, marketing, lembretes, cliques de enquete, status pendente nem custo interno de transporte.

Crucial: a atestação de entrega e identidade do paciente ainda é fornecida por um adaptador de confiança **não implementado como integração de produção**. Nenhuma cobrança, recebimento bancário ou emissão fiscal está ativa. Os preços `SIMULATION_PLANS` são apenas hipóteses de viabilidade econômica.

## Reflexo das seis frentes

1. **Segurança:** configuração inesperada falha antes de gerar valor numérico.
2. **Agenda:** cancelamento ou clique de horário não gera unidade faturável.
3. **Integrações:** mensagens só poderão ser elegíveis quando autenticação e vínculo oficial ao paciente estiverem demonstrados; não foi ativado Meta.
4. **Cobrança:** descontos explícitos e mês gratuito precisam ser confirmados com tipos corretos; nenhuma alteração retroativa de contrato mensal.
5. **Captação B2B:** preço comunicado ao comprador permanece dependente de revisão humana de impostos, mensagens e margens.
6. **Experiência:** acompanhamento de paciente sem agendamento pode contar como atendimento do assistente somente após serviço prestado e prova de entrega, jamais por mensagem recebida ou clique.

**Restrições:** `main`, Render público, NÁUTILOS, clínicas reais, Google, Meta, pacientes, envio de mensagens e faturas permanecem intocados. A versão candidata ainda exige validação de testes offline e gates legais/técnicos antes de produção.
