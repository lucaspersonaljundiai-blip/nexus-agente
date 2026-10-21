# NEXUS — Recibos de custo interno assinados no sandbox

Data: 21 de outubro de 2026. Incremento cumulativo ao PR #21. Esta documentação diferencia com rigor **comprovante fictício** de evidência financeira real.

## O que mudou

O novo `nexus_adaptacao/cost_receipt_sandbox.py` recebe um envelope JSON de até 2 KB, com assinatura HMAC-SHA256 conferida sobre os bytes **antes** de interpretar o documento. O contrato exige clínica explícita, operação pseudônima `op-…`, identificador de mensagem `mock-msg-…`, resultado declarado e custo em BRL com até seis decimais.

Somente três resultados podem alterar o livro de **custos internos**:

- `accepted`: registra custo real **simulado** no `MessageCostLedger`, inclusive quando exceder a estimativa e o orçamento; não representa entrega ao paciente.
- `failed_before_send`: devolve orçamento apenas se a reserva original estava comprovadamente não utilizada. Um envio anteriormente incerto **não pode** ser liberado com essa simples mensagem.
- `unknown`: conserva o orçamento reservado e mantém a intenção em `review_required`. Apenas comprovação posterior validada permite fechamento.

São rejeitados campos extras (incluindo nome, telefone e motivo clínico), chaves duplicadas, assinatura trocada, operação de outra clínica, timestamp antigo/futuro, custo incompatível com resultado e identificadores que se pareçam com comprovantes Meta reais. Repetições idênticas não registram despesa novamente. O registro de mensagens **não gera paciente faturável**.

## Cinco frentes do NEXUS

1. **Segurança:** autenticação fictícia de integridade por HMAC; isolamento de clínicas, bloqueio de replay contábil e quarentena de resultados ambíguos.
2. **Agenda:** recuperação de horários por cancelamento continua dependente do motor protegido já testado; um recebimento de custo nunca oferece, agenda, cancela ou antecipa consulta.
3. **Integrações:** fronteira de transporte simulada, sem API Meta, Google ou rede. A assinatura é feita com **chave de testes**, não alega autenticação oficial do provedor.
4. **Cobrança:** somente custo interno do serviço. O comprador continua em plano por **clínica e pacientes distintos atendidos**, nunca mensagem, token, letra ou profissional. Nenhuma fatura é gerada.
5. **Captação:** pode sustentar uma demonstração com dados fictícios e limites financeiros sem promessas de cobrança automática ou integrações operacionais.

## Cuidados para implantação

**Webhook de status WhatsApp NÃO informa um custo unitário em reais com autoridade financeira.** Não reinterpretar um status `delivered` ou `read` como comprovante monetário. Um adaptador real precisa associar corretamente eventos de transporte a documentos oficiais de custo/precificação, controlar consumo de IA, registrar FX/tarifas e conciliar faturas com tolerância para atrasos.

O booleano `authenticated_receipt` já existente no ledger é apenas contrato interno para código de confiança, não verificação criptográfica. Este sandbox verifica sua **própria** assinatura antes de chamá-lo; ainda não faz autenticação de provedores externos, não cria cadeia real de prova e não é um endpoint de produção.

## Execução dos testes

`cd nexus_integrado && python -m unittest discover -s tests -p 'test_cost_receipt_sandbox.py' -v`

`cd nexus_integrado && python scripts/run_test_shards.py`

Nenhum dado real de clínica, nenhum contato, nenhuma fatura, nenhuma mensagem enviada e nenhuma alteração no projeto NÁUTILOS. O novo código está isolado e não é publicado no Render.
