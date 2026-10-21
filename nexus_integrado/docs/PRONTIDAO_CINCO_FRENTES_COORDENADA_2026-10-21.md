# Assistente NEXUS — Pré-verificação coordenada das cinco frentes

Data de trabalho: 21/10/2026. Base: PR #19, 1.867 testes offline aprovados. Este documento acompanha novo código e testes, com validação própria no GitHub Actions. **Nenhuma operação real foi liberada.**

## Mudança técnica desta rodada

Novo módulo **nexus_adaptacao/five_fronts_operational_gate.py**:

1. `assess_fictional_patient_offer`: combina uma `CalendarView` + `CalendarSource` fictícias, operador tipado, escopos e validade da origem, consentimento para contato declarado pelo chamador, orçamento mensal persistente `MessageCostLedger` e enquetes já existentes por **dia**, **horário** ou **sem preferência**.
2. `assess_fictional_b2b_demo`: bloqueia demonstração comercial quando o CRM está fora da etapa correta, sem autorização B2B, sem diagnóstico, sem preparação do piloto, com revisão de custos ou operador sem função de gestão. Utiliza os contratos `B2BLead`, `ClinicProfile`, `PeriodTotals` e `decide_fictional_pilot`.

As funções são **somente de decisão**. Nenhum envio, consulta marcada, fatura, automação em produção ou dado clínico é aceito. A autorização humana real, acesso ao Google, Meta e verificação de recibos continuam gates separados.

## Frente 1 — Segurança

- Isolamento de clínica e operador, sessão declarada autenticada, sessão recente e bloqueio de clínica pausada.
- Falha fecha o menu sem expor horários, orçamento ou informações do paciente.
- Autorização/consentimento é uma **afirmação do chamador**, ainda NÃO uma autenticação real do NEXUS. Nenhum retorno autoriza contato externo.
- Proíbe fingir leitura real do Google em uma simulação: `source.provider` precisa ser `offline_mock`.

## Frente 2 — Atendimento e agenda

- Apenas uma agenda fictícia com escopo permitido e sincronização recente pode originar enquetes.
- As escolhas aproveitam `preference_options` e `slots_for_choice`, sem implementar lógica duplicada de calendário.
- Cenários de agendamento novo e cancelamento são diferenciados no contexto, mas cancelamento externo e autorização de antecipação permanecem **não comprovados**.
- A escolha por um clique nunca confirma: antes da escrita real, serão exigidas atualização de calendário, dupla confirmação e proteção contra dupla reserva.

## Frente 3 — Integrações

- Nenhuma chamada externa: preparação para futuro adaptador Meta/Google, com **bloqueio integral de envio real**.
- Reforçar no adaptador futuro a autenticação independente do operador, comprovante de origem da agenda e conciliação dos custos com recibos autênticos do fornecedor.
- O sandbox público do Render fica na sua branch atual; este módulo não o implanta e não pede novos serviços.

## Frente 4 — Cobrança e custos

- Verificação de saldo interno por clínica/mês, estimativa exata em BRL, limite atingido, gastos reais acima do teto e entrega em quarentena.
- A verificação é **read-only e não reserva recursos**; por isso, não deve ser usada como autorização de envio em sistema concorrente. Futuro worker deverá fazer reserva transacional com o `MessageCostLedger` antes de qualquer chamada Meta.
- A política ao comprador continua: assinatura por clínica e excedente de **pacientes únicos atendidos**, nunca cobrança unitária por mensagem, profissional ou token.
- Nenhum atendimento ou faturamento é produzido por esses contratos.

## Frente 5 — Captação B2B

- Pré-verificação gerencial com CRM e consentimento, separada do paciente.
- Escore e prontidão são **hipóteses internas**; estágio "identificado" não pode ser convertido automaticamente em demonstração autorizada.
- Sem contato com empresas, coleta de leads ou proposta vinculante.

## Testes adversariais

Novo arquivo: `tests/test_five_fronts_operational_gate.py`. Cobre clínica cruzada, operador pausado, sessão inválida, Google falsamente conectado, origem revogada, agenda vencida, prioridade por dia/hora, consentimento recusado, custo saturado/estourado, mensagem incerta, repetição que não altera orçamento, lead desqualificado, função da recepção e revisão de custos.

Comandos:
- `cd nexus_integrado && python -m unittest discover -s tests -p 'test_five_fronts_operational_gate.py' -v`
- `cd nexus_integrado && python scripts/run_test_shards.py`

**Não mesclar `main` automaticamente, não implantar no Render, não acessar pacientes, não enviar mensagens nem emitir faturas. NÁUTILOS intocado.**
