# NEXUS — autorização e orçamento de IA em uma transação (offline)

Data: 21/10/2026. PR #26 (rascunho). **Nenhum crédito Claude foi consumido.**

## Entrega e evidência

- `nexus_adaptacao/paid_ai_atomic_gate.py` consolida o pré-requisito de **autorização do proprietário por operação** com a **reserva do teto global e por clínica** em uma única transação SQLite (`BEGIN IMMEDIATE`).
- `tests/test_paid_ai_atomic_gate.py` testa aprovação ausente, orçamento ausente, troca de clínica, finalidade/modelo/provedor diferentes, custo excessivo, vencimento, repetição, reinício, concorrência entre clínicas, falha SQL injetada após consumir autorização e reversão atômica.
- CI completo do commit `5c4b5ae679f93f07beae86a67b686b17b201ec4f`: **2.644 testes aprovados em 98 módulos**. Execução: https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39650499716

## Regra do proprietário

Sempre que alguma ação **puder gastar créditos pagos** de IA, avisar previamente finalidade, modelo, dados envolvidos e limite estimado; pedir aprovação **para aquela operação**. `Continue` e `vai em frente` são autorizações para desenvolvimento gratuito, **não** para consumo de crédito. Não contratar, recarregar nem habilitar cobrança automática sem autorização.

O sistema segue bloqueado por padrão:

1. O operador autenticado solicita autorização explícita do proprietário para uma única operação; a simulação `PaidAICallApproval.approve` exige a atestação upstream e registra clínica, ID opaco, finalidade permitida, modelo, teto em USD e vencimento.
2. Orçamentos global e por clínica precisam estar configurados de forma conservadora no **mesmo arquivo SQLite de teste** (`OfflineAIBudget`).
3. `OfflineAtomicAISpendGate.claim_approved_budget` verifica a mesma clínica, operação, finalidade, modelo, provedor Anthropic, teto individual, expiração, mês operacional e ambos os saldos.
4. Em um único `BEGIN IMMEDIATE`, grava `claimed` e a reserva financeira. Falha em qualquer etapa dá rollback de ambos. Limite insuficiente mantém a autorização intacta, não faz chamada externa e devolve recusa.
5. Depois de um `claimed`, a mesma operação nunca pode ser reutilizada; o desfecho desconhecido **fica retido e exige reconciliação independente**, sem reenvio automático.

**Nenhuma função do módulo envia requisição, contém SDK Anthropic, credencial, conversa ou texto de paciente.** O retorno `allowed=True` significa APENAS que duas mudanças locais foram persistidas juntas; `production_approved=False`. Nunca usá-lo sozinho como autorização para API real.

## Riscos ainda abertos antes de conectar Anthropic

- Identidade forte do proprietário, autenticação de cada clínica/operador, trilha de aprovações assinada, revogação e proteção contra entrada controlada por paciente/LLM.
- Banco durável com transações em múltiplos processos e servidores; mesmo banco para consentimento e reserva; backups restaurados e monitoramento.
- Orçamento central persistente, alertas e saldo verdadeiro do fornecedor, ausência de recarga automática, preços verificados e limites duros no provedor.
- Vinculação atômica ao envio real e reconciliação de recibos/erros ambíguos; não duplicar chamadas e não tratar `claimed` como custo efetivamente cobrado.
- O mês de teste usa `America/Sao_Paulo`; produto nacional deve configurar fuso por clínica e política de fechamento.
- Avaliação LGPD, base legal, minimização, retenção, contratos e tratamento de dados sensíveis antes de qualquer chamada com pacientes reais.
- O protótipo atual contém outros dois módulos de teste, `paid_ai_call_approval` e `paid_ai_global_budget`; **não ativar suas chamadas independentes na produção**. Usar o gate atômico para o teste integrado enquanto o desenho produtivo é auditado.

## Regras comerciais inalteradas

O cliente paga **um contrato por clínica**, escolhendo faixas de **pacientes únicos atendidos pelo assistente**, com excedente por paciente após franquia. Preços por mensagem, token e por profissional são apenas custos internos do NEXUS.

## Situação e próximos portões

PR #26 continua um rascunho offline; a aplicação de demonstração do Render permanece sem dados reais, faturamento ou integração Google/Meta/Claude. Prioridades externas: OAuth Google oficial do backend para `NEXUS — TESTES` em leitura, segredo fora do código, e webhook Meta oficial com inbox seguro. Só avançar para pacientes reais após autenticação multi-clínica, LGPD, backup testado, confirmação dupla, monitoramento e piloto aprovado.
