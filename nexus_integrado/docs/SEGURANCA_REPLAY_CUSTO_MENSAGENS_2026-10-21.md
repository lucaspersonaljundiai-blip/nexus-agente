# NEXUS — Bloqueio de replay de reserva de custo

**Data:** 21/10/2026. Alteração em desenvolvimento offline, acumulativa à verificação conjunta das cinco frentes do PR #20.

## Problema identificado

A função `MessageCostLedger.reserve` já garantiu que uma intenção repetida não consumisse um segundo crédito do orçamento, mas retornava `allowed=True` para uma repetição idêntica ainda em estado `reserved`.

Um conector futuro que tratasse `allowed=True` como autorização de enviar uma mensagem poderia reenviar a mesma oferta após timeout ou reinício. O fornecedor externo poderia receber duas mensagens, ainda que a reserva de custos aparecesse uma única vez.

## Correção

- **Somente a primeira reserva aprovada retorna `allowed=True`.**
- Repetir a mesma operação retorna `allowed=False`, `replay_blocked=True`, `idempotent=True`, com o estado original preservado.
- Repetições `reserved` e `review_required` exigem reconciliação ou revisão; nunca são autorização para repetir envio.
- Repetições liquidadas ou liberadas continuam bloqueadas. Identificador repetido com conteúdo, mês ou clínica divergente não é aceito.
- O primeiro registro de gasto continua durável, sob transação SQLite por clínica.

## Aplicação nas cinco frentes

1. **Segurança:** prevenção de duplo envio causado por replay/reinício.
2. **Agenda:** uma oferta de vaga não pode ser reenviada só porque sua reserva interna foi lida novamente.
3. **Integração:** regra explicitamente documentada para futuro worker de Meta; o `allowed=True` inicial ainda **não autoriza** transporte real, pois falta autenticação, claim/lease de envio, confirmação de elegibilidade e reconciliação com provedor.
4. **Cobrança:** nenhum paciente faturável, plano ou mensagem cobrada ao cliente é alterado; custos internos continuam limitados.
5. **Captação:** demonstração de previsibilidade e segurança sem alegar envio ou faturamento de clientes.

## Verificações

Quatro novos testes em `tests/test_message_cost_ledger.py`: vinte workers concorrendo pelo mesmo identificador devem produzir apenas uma primeira permissão; reinício impede nova autorização; intenção já liquidada ou em quarentena jamais autoriza nova tentativa.

**Limites:** teste offline, não implementa envio exatamente uma vez na Meta e não é prova de proteção distribuída em produção. Não alterar `main`, não publicar, não enviar WhatsApp e não tocar NÁUTILOS.
