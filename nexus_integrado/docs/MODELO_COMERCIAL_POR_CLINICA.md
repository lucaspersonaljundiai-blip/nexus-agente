# NEXUS — cobrança por clínica com franquia de pacientes atendidos

**Estado:** proposta simulada, sem tabela aprovada, sem faturamento real, sem conexão Meta/Google. Não apresentar preço como oficial nem cobrar clínicas.

## Princípio

**Uma assinatura por clínica/unidade** (e não por médico), com todos os profissionais dessa unidade compartilhando a franquia mensal de **pacientes únicos atendidos pelo NEXUS**. Cada unidade física independente deve ter contrato próprio, salvo condição empresarial futura. Serviços e recursos são definidos contratualmente, mas **o número de médicos não é a unidade de cobrança**.

O cliente escolhe, antes de contratar, o plano que corresponde ao volume mensal esperado. O valor adicional por paciente excedente é previamente informado, e o painel deve alertar em 80%, 100% e acima de 100% da franquia, oferecendo alteração de plano para o ciclo seguinte. Não alterar o plano no meio do ciclo sem autorização expressa. O simulador `suggest_plan` poderá apresentar a alternativa financeiramente mais barata para o volume previsto, sem modificar contratos automaticamente.

## Cotações exclusivamente hipotéticas

| Plano | Franquia mensal | Base mensal | Excedente por paciente |
|---|---:|---:|---:|
| NEXUS Essencial | 300 | R$ 697,00 | R$ 2,50 |
| NEXUS Avançado | 800 | R$ 1.197,00 | R$ 1,80 |

Estes números **não** são uma promessa, contrato ou oferta publicada. Precisam de teste com custo real de WhatsApp, consumo de IA, hospedagem, suporte, impostos, inadimplência e margem. Não presumir que o plano avançado tem funcionalidades clínicas superiores; o valor aqui é a franquia maior. Nenhuma característica clínica deve ser desligada para forçar upgrade.

## O que é um paciente atendido?

1. Um paciente identificado de forma consistente por clínica (identidade de origem autenticada) e que recebeu do NEXUS uma **resposta de serviço efetivamente entregue** no período de faturamento.
2. Mesmo sem marcar consulta, conta **uma vez naquele mês**; várias mensagens, novas conversas, profissionais ou remarcações **não** criam outra unidade de cobrança para o mesmo paciente na mesma clínica/mês.
3. Atendimento em outro mês pode contar novamente. Pacientes de outra clínica contam para o contrato daquela clínica.
4. Apenas receber uma mensagem, criar oferta interna, preparar lista de espera, enviar divulgação, gerar lembrete isolado, obter falha de entrega ou receber status 'sent' não caracteriza atendimento faturável.
5. Um profissional usando o sistema internamente nunca deve ser contado como paciente.
6. Dados pessoais não devem constar no extrato financeiro; guardar só identificadores pseudonimizados via HMAC. A chave deve permanecer fora da base de dados, em cofre de segredos, com política de rotação que não altere a contagem durante um ciclo.
7. Evitar cobranças indevidas por paciente duplicado com troca de telefone/identidade; isso requer política de reconciliação de identidade e contestação previamente definida.

O comprovante técnico da entrega deverá ser recebido de fonte confiável e validado antes de alimentar o livro de atendimentos. O protótipo atual **não** autentica webhooks reais por si só; o adaptador oficial Meta ainda precisa integrar e provar essa associação. Enquanto não houver isso, o resultado é **simulação**, não fatura.

## Fórmula

`total = mensalidade - desconto permitido sobre mensalidade + max(0, únicos_atendidos - franquia) × excedente_por_paciente`

O mês gratuito do **Programa Parceiro Fundador NEXUS** é **R$ 0**, sem atendimento real nesse período de observação. Após eventual contrato pago, a hipótese de desconto de 50% durante três meses aplica-se **à mensalidade base**, enquanto o consumo além da franquia fica em valor normal; isso ainda precisa de aprovação explícita e cláusula clara no termo comercial.

## Evidência técnica

`nexus_adaptacao/billing.py` oferece cálculo, livro SQLite de entregas idempotentes, isolamento por clínica, fechamento por fuso `America/Sao_Paulo`, registro de planos travados por ciclo, cálculo de excedentes, relatório de uso e alertas. `tests/test_billing.py` simula concorrência, falhas, repetição de contatos e período gratuito. A execução atual não está integrada à API de agendamento nem à Meta. Para reprodução: `python -m unittest discover -s tests -p test_billing.py -q` e `python demo_billing.py`.

## Próximos controles obrigatórios antes de cobrar

- Autenticar eventos do provedor e mapear mensagem entregue para um atendimento real do NEXUS, com vínculo de clínica/paciente e consentimento;
- impedir adulteração pelo operador e guardar evidência imutável/auditável sem dados de saúde;
- definir período, horário, identidade, integração de custos da Meta e regras de estorno/contestação;
- relatório auditável por clínica com contagem e gasto estimado, sem conteúdo de conversas;
- determinar limite de mensagens e custo de IA por atendimento para prevenir uso abusivo ou margem negativa, sem cobrar por palavra ao cliente;
- revisar condições com jurídico e financeiro e validar produção multi-clínica com LGPD, retenção e segurança.
