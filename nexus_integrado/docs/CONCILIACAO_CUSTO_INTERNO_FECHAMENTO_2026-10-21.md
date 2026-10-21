# NEXUS — Revisão mensal conservadora de custos e pacientes

Data: 21/10/2026. Acompanhamento do candidato consolidado de pré-piloto em rascunho, PR #25.

## Dois problemas corrigidos nesta rodada

### Integridade do comprovante fictício

Em `cost_receipt_sandbox.py`, um documento sintético assinado precisava citar uma operação válida, porém não verificava se seu `message_id` pertencia àquela mesma operação.

O gateway agora exige `mock_message_id_for_intent(fixture_signing_key, clinic_id, operation_id)`: uma ligação HMAC determinística entre **clínica + intenção opaca de custo + ID de mensagem fictício**. Um comprovante assinado que associe a mensagem de outra intenção não é aceito, mesmo com assinatura de formato correto. Testes incluem erro entre operações, clínicas, chave fraca e IDs diferentes.

**Não é autorização Meta**: status do WhatsApp não é demonstrativo de custo financeiro em reais; a identidade gerada não é `wamid`, não há envio real, OAuth ou fatura oficial.

### Prévia de fechamento mensal reconciliada

Novo método opt-in `preview_reconciled_month_close` em `billing_close.py`, preservando a função histórica de prévia. Combina três livros distintos:

1. `BillingLedger`: conta apenas pacientes distintos efetivamente atendidos por clínica e mês; sem per-professional/message billing.
2. `ProviderReceiptLedger`: identifica comprovantes de status conflitantes da clínica.
3. `MessageCostLedger`: controla teto **interno** por mês/clínica, despesas confirmadas, reserva não fechada, incertezas e gastos acima do teto.

A prévia **não fica pronta para revisão humana** se faltar teto de custos configurado, houver reserva em aberto, entrega incerta ou custo interno acima do teto. Também mantém bloqueios por mês incompleto, disputas abertas, inconsistência do provedor e cenários financeiros sob revisão.

Concluir a conciliação não emite fatura, não cobra pacientes, não publica preço, não faz alteração de contrato e **não autoriza produção**. As bases SQLite são separadas; sua leitura não fornece transação distribuída, e é somente teste offline. Futuro fechamento real requer snapshot consistente, política fiscal e aprovação humana.

## Trabalho nas cinco frentes

**Segurança:** comprovantes sintéticos amarrados a clínica/operação/mensagem; replays contabilizados com idempotência; fechamento não ignora mensagens incertas.

**Atendimento e agenda:** pacientes atendidos permanecem contabilizados por atendimento comprovado, não por proposta de horário, antecipação, recuperação ou clique de enquete.

**Integração:** reforço da fronteira de recibos de custos simulados, que não substitui a verificação das APIs oficiais Google e Meta.

**Cobrança:** teto interno em BRL, bloqueios por divergência e fechamento mensal por clínica com franquia de pacientes únicos. Mensagens, tokens, frases e profissionais nunca são unidades adicionais de cobrança ao contratante.

**Captação de clínicas:** a demonstração comercial pode explicar margens previsíveis e prestação de contas sem atribuir receita aos cancelamentos ou apresentar tarifas fictícias como preços finais.

## Evidências

- `tests/test_cost_receipt_sandbox.py`: +6 testes para identidade de mensagem vinculada ao custo.
- `tests/test_reconciled_month_close.py`: 18 testes de reconciliação, excesso, atraso, isolamento multi-clínica, contagem única por paciente e ausência de faturamento.
- `python scripts/run_test_shards.py` deve passar no CI de PR para validar a regressão completa após esta documentação.

## Bloqueios mantidos

Não mesclar `main`, não publicar versão com mutações no Render, não enviar WhatsApp nem criar eventos no Google em nome de clínicas reais, não inserir pacientes verdadeiros e não modificar NÁUTILOS. A revisão de produção ainda depende dos nove gates externos.
