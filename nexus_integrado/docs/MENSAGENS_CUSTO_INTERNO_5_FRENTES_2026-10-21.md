# NEXUS — Travamento de custo interno por clínica

Data: 21/10/2026. Base: PR #18 (1.836 testes offline aprovados). Este incremento requer aprovação própria no GitHub Actions.

## Regra comercial invariável

A clínica compra uma assinatura por clínica com franquia de **pacientes distintos efetivamente atendidos pelo assistente** e excedente por paciente. Profissionais adicionais não são faturados separadamente. Tokens, letras, frases e mensagens são apenas **custos internos do NEXUS**, nunca unidades adicionais de faturamento ao contratante.

## Novo componente

Arquivo: nexus_adaptacao/message_cost_ledger.py; classe MessageCostLedger.

- **Antes** de um envio futuro: reservar uma estimativa do custo interno com identificador opaco, por clínica e mês, com transação SQLite BEGIN IMMEDIATE, teto financeiro fixo no mês e idempotência.
- **Depois** de um recibo autenticado no transporte futuro: registrar o custo real, inclusive quando ele ultrapassar a estimativa ou o teto. Não esconder excedentes. Bloquear novas reservas se o teto já estiver excedido.
- **Falha certa de envio**: liberar reserva somente quando o fornecedor confirmar que a mensagem não foi enviada.
- **Envio incerto / timeout**: quarentena review_required, consumindo o orçamento reservado; nenhuma nova tentativa automática nem liberação presumida. Um recibo autenticado posterior pode fechar contabilmente a reserva.
- **Repetição, concorrência e reinício**: a mesma intenção por clínica não pode cobrar nem reservar duas vezes. Cada operação exige identificador aleatório no formato op- e 32 caracteres hexadecimais; identificadores de pessoas e mensagens nunca são armazenados.
- Dinheiro calculado com Decimal em BRL a seis casas; sem arredondamento implícito nem tarifas fixas inventadas.

## Cinco frentes

1. Segurança: isolamento entre clínicas, transações e quarentena de respostas ambíguas; dados agregados, sem telefone nem conteúdo clínico.
2. Agenda: o coordenador de cancelamento/antecipação já existe offline; esta camada é um futuro pré-requisito para enviar uma **oferta** sem explosão de custos. Nenhuma vaga é oferecida, reservada ou confirmada aqui.
3. Integrações: boundary estrito para adaptador de Meta futuro; recebimento de recibo precisa autenticar provedor e vincular mensagem à intenção. Não existe integração real nesta entrega.
4. Cobrança: teto interno por clínica e mês, idempotência, reconciliação; nenhuma fatura ou paciente faturável é produzido pelo ledger.
5. Captação: o argumento B2B do custo previsível pode entrar na demo, **sem** divulgar a tarifa fictícia ou prometer custo ilimitado. Sem contato real nem campanha.

## Escopo e limitações

O módulo não executa envio real, não valida a origem dos recibos (apenas exige atestado booleano do adaptador confiável), não cobre multi-worker distribuído e não integra diretamente o serviço de agendamento. SQLite é **somente de demonstração**. Antes do primeiro piloto real: autenticação tenant/operador, testes de crash entre envio e recibo, limites por paciente, reconciliação dos custos oficiais Meta/IA, política de retenção LGPD, monitoramento e os nove gates de produção.

## Verificação

- cd nexus_integrado && python -m unittest discover -s tests -p 'test_message_cost_ledger.py' -v
- cd nexus_integrado && python scripts/run_test_shards.py

Sem merge automático, sem Render, Meta ou Google em produção, sem acesso a pacientes reais, sem mudanças no NÁUTILOS.
