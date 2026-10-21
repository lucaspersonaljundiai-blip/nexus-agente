# NEXUS — Desenvolvimento em três frentes, sandbox offline

**Escopo:** continuação da versão anterior de cobertura documental de 1.321 testes. Esta atualização acrescenta módulos e testes sem tocar no NÁUTILOS e sem ativar operações externas.

## Frente 1 — Integração do atendimento ao contador

Módulo: `nexus_adaptacao/billing_gateway.py` e método interno em `billing.py`.

- Uma **resposta de serviço simulada**, previamente vinculada ao paciente e à clínica, somente entra na contagem após recibo assinado de entrega (`delivered` ou `read`) de um canal de teste.
- Registro prévio exige indicador explícito de consentimento. Mensagens desconhecidas, sem assinatura, assinatura adulterada, canal de outra clínica, categoria `offer`, `marketing`, `reminder`, `sent` e `failed` são recusadas como prova de atendimento.
- O ID externo do paciente é transformado em HMAC; nomes, telefone, motivo de consulta, exames e texto de mensagens não entram no banco.
- Primeiro atendimento entregue ao paciente no mês conta uma vez, mesmo com 2+ respostas; replays e mensagens `read` de uma resposta já contada não alteram a competência mensal.
- **Não há integração com API Meta real.** Um registro de saída é uma declaração do simulador, não uma garantia de atendimento verdadeiro. Nenhum endpoint externo está aberto.

**Atenção para implantação:** o hook interno `record_verified_digest` nunca deve ser publicado como rota nem chamado diretamente por fontes não confiáveis. O adaptador de produção deve comprovar identidade por clínica, consentimento, existência de resposta de serviço real aceita pelo provedor, assinatura, recibos, gestão de segredos, auditoria, HTTPS e política de exceções (ex.: leitura tardia). As etapas ainda estão pendentes. Não utilizar o sandbox para faturar pacientes reais.

## Frente 2 — Precificação e margem por clínica

Módulo: `nexus_adaptacao/billing_forecast.py`.

- Premissas **configuradas explicitamente**: mensagens médias por paciente, tarifa média do provedor, custo variável de IA, custo fixo e taxa do meio de pagamento.
- Projetam-se custo do WhatsApp, custo da IA, contribuição estimada, porcentagem de margem, mês grátis e desconto de Parceiro Fundador.
- Compara o custo estimado dos planos para a clínica e indica o mais econômico, **sem alterar contrato automaticamente**.
- Nenhum valor é tabela comercial oficial; os modelos R$ 697/300 e R$ 1.197/800 são apenas simulações. Tarifas Meta mudam por tipo de mensagem e regras aplicáveis; não foi assumido preço unitário oficial.

## Frente 3 — Agente comercial offline

Módulo: `nexus_adaptacao/commercial_pipeline.py`.

- Organizações (clínicas e potenciais afiliados), endereço público, fonte, data e hipótese de aderência; deduplicação por domínio.
- Estágios de prospecção: identificada, qualificada, contato autorizado, respondeu, reunião, interessada, selecionada, desistente ou não contatar.
- Fila ordenada de próximos passos, sem propaganda disparada, sem dados de pacientes.
- Seleção atômica de **até três Parceiros Fundadores NEXUS**, apenas clínicas interessadas; afiliados são categoria diferente. Operação explícita de desistência libera vaga e preserva auditoria.
- Meta de R$ 10.000/45 dias continua **cenário hipotético** sem cobrança ou receita confirmada. A oferta é somente futura: 30 dias gratuitos como observador; depois, se houver contratação, 50% nas primeiras três mensalidades. Desconto permanente segue sem percentual definido.
- **O agente não está rodando sozinho**: o módulo é um CRM programático de demonstração. Pesquisa de mercado real, automações de rotina, aprovações de mensagens e canais externos dependem de integração posterior.

## Evidência dos testes

- `tests/test_billing_gateway.py`: 21 testes novos.
- `tests/test_billing_forecast.py`: 14 testes novos.
- `tests/test_commercial_pipeline.py`: 23 testes novos.
- **58 novos**, com execução e aprovação verificadas.
- Regressão dirigida dos módulos relacionados: 235 testes, OK.
- **Regressão integral em lotes independentes**: 1.148 testes atuais distribuídos igualmente em quatro lotes de 287 testes, todos **OK**; 231 testes históricos, também **OK**. **Total comprovado nesta rodada: 1.379 testes aprovados.**
- O quarto lote foi interrompido por timeout da invocação inicial; foi reexecutado isoladamente com saída nominal, concluindo `Ran 287 tests ... OK`.
- Os alertas antigos de `ResourceWarning` por conexões SQLite em partes históricas ainda não foram resolvidos; requerem revisão antes de produção.

## Demonstração

```bash
cd nexus_integrado
python demo_three_tracks.py
python -m unittest discover -s tests -p 'test_billing_gateway.py' -q
python -m unittest discover -s tests -p 'test_billing_forecast.py' -q
python -m unittest discover -s tests -p 'test_commercial_pipeline.py' -q
python -m unittest discover -s . -p 'teste*.py' -q
python run_regression_shards.py 0
python run_regression_shards.py 1
python run_regression_shards.py 2
python run_regression_shards.py 3
```

**O fluxo de observação não está ligado a agendas reais**. Não utilizar dados pessoais ou sensíveis, nem apresentar métricas de simulação como receita real recuperada.