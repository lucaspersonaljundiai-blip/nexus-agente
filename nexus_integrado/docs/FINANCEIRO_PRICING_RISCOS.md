# Projeções financeiras, limites de custo e excedentes

**Base de teste, não preço autorizado:** Essencial R$ 697/mês, 300 pacientes, excedente R$ 2,50; Avançado R$ 1.197/mês, 800 pacientes, excedente R$ 1,80. A unidade de contratação é a **clínica**, não o médico; cada paciente com resposta de serviço comprovadamente entregue conta uma vez por mês e clínica.

`Faturamento = mensalidade com descontos autorizados + (únicos acima da franquia × tarifa por excedente)`.

`Contribuição projetada = faturamento - (mensagens médias × pessoas atendidas × custo médio do provedor) - (pessoas atendidas × custo IA/pessoa) - infraestrutura - suporte - impostos estimados.`

O módulo `financial_scenarios.py` implementa essa simulação com `Decimal`, rejeitando números negativos, frações superiores a 100% e NaN/Infinity. Não supõe preços da Meta, OpenAI ou Render: as premissas devem ser preenchidas com faturas e telemetria do piloto. Não gera fatura, nem atribui status de mensagem real.

## Risco de ultrapassagem e abuso

- Sempre mostrar contador de **pessoas únicas**, não palavras, tokens ou mensagens faturadas ao cliente.
- Definir alertas de 80%, 100% e excedente, sem mudança unilateral de contrato. Proibir surpresas de preço; oferecer contrato com limites e teto de excedentes se aprovado comercialmente.
- Monitorar custo interno médio e distribuição de mensagens por pessoa, com orçamento por tenant, fila de revisão de comportamentos anormais e opção de pausar automação com segurança.
- Cobrança só após evento de entrega autenticado, identidade consistente e tipo elegível de serviço, sem cobrança por marketing, lembretes isolados ou falhas.
- Prever exceções, identidade duplicada/mesclada, estornos, contestação documentada e períodos de retenção financeira separados de dados clínicos.

## Por que não aprovar preço ainda

Sem dados reais de volume/mensagens/custo/tempo de suporte, a margem pode ser negativa. A simulação deve ser repetida para cenários conservador, esperado e estresse. Impostos exigem análise tributária, não a fórmula ilustrativa. Plano sem anúncios extras por profissional é diferencial comercial sujeito à prova de custo e capacidade de suporte.
