# Assistente NEXUS — Continuidade coordenada das 10 frentes

**Data:** 21/10/2026 (Brasil). **Tipo:** desenvolvimento + regressão local + proposta de CI. **Não é lançamento.**

## Linha de base e evidência de testes

- Fonte: `Assistente_NEXUS_10_Frentes_1434_Testes_2026-10-20.zip` preservada integralmente em nova pasta de desenvolvimento.
- Foram acrescentados **69 testes** em `tests/test_ten_fronts_round3.py`; todos aprovados.
- Regressão refeita usando `scripts/run_test_shards.py` com caminhos de importação adequados para fixtures legados. **1.503 testes aprovados**: 258 + 226 + 298 + 276 + 214 atuais = 1.272; mais 231 históricos.
- A primeira tentativa de regressão teve erros de importação devido ao executor ad hoc (que não incluía `tests/` no `PYTHONPATH`); após corrigir o executor, todos os grupos passaram. Não se omitiram os testes problemáticos.
- Logs e evidências locais: `NEXUS_Rodada3_Testes_2026-10-21.json` e logs por grupo. Os avisos históricos de SQLite não fechado continuam e não foram corrigidos.

## Mudanças reais realizadas nesta rodada

1. `availability_contract.py`: validação de vagas e snapshot recente, priorização por dia/horário, paginação dos menus através do módulo existente, seleção inicial selada com HMAC vinculada a clínica/pessoa/vaga/expiração, e conferência posterior da vaga. Não faz confirmação nem acessa Google.
2. `provider_receipts.py`: validação de webhook simulado assinado pelo módulo de envelope existente; exige evento somente de status, transação SQLite durável, isolamento por clínica, idempotência de recibos, monotonicidade de estado, conflitos persistidos para revisão, não registra dados clínicos ou identificadores brutos. Recebimento de status **não** gera cobrança.
3. `clinic_economics.py`: consulta os módulos existentes de custo e orçamento e exige revisão quando o teto de custo/margem for ultrapassado. Uma assinatura por clínica, sem cobrar por profissional, mensagem ou letra. Os valores são **hipóteses**, não tarifas atuais.
4. `privacy_dashboard.py`: aceita apenas agregados validados e suprime estatísticas em coortes pequenas. Não faz autorização de tenant, que permanece responsabilidade do servidor.
5. `pilot_decision.py`: classifica oportunidades de demonstração offline com permissão empresarial, qualificação e custo. Não coleta leads nem envia mensagens.
6. `scripts/run_test_shards.py`: executor determinístico da suíte atual e histórica (biblioteca padrão, sem credenciais externas). Proposta de GitHub Workflow em `.github/workflows/nexus-pr-regression.yml` para revisão em PR e acionamento manual; CI ainda depende de execução/validação no GitHub.
7. `docs/RODADA_3_10_FRENTES_2026-10-21.md` e `docs/CHECKLIST_PUBLICACAO_2026-10-21.md`: matriz das 10 frentes e nove portões de segurança/produção.
8. `demo_ten_fronts_round3.py`: exercício offline reprodutível e resultado em `NEXUS_Demo_Rodada3_2026-10-21.json`: 0 mensagens, 0 eventos, 0 consultas confirmadas, 1 recibo fictício e 1 repetição ignorada, 0 pessoas faturadas.

## Situação por frente

| Frente | Avanço | Limite |
|---|---|---|
| Agenda | Filtragem temporal e seleção vinculada ao slot | sem verificação diretamente no Google |
| Integração | Recibos assinados e reconciliação local | sem credenciais Meta/Google reais |
| Segurança | HMAC, isolamento, incidente persistente e bloqueio de dados mistos | LGPD operacional não testada |
| Cobrança | Margem, capacidade e teto de gasto simulados | sem fatura/contrato validado |
| Captação | Priorização e triagem consentida | nenhum lead contatado |
| Atendimento | Enquetes e exigência explícita de segundo clique | sem transporte real |
| Painel | Ocultação de coortes pequenas | sem autenticação web real |
| Testes | 1.503 aprovados em 6 grupos; runner para CI | CI remoto a validar |
| Comercial | Classificação de demonstração e riscos | preços ainda hipotéticos |
| Escala | Ledger transacional com separação lógica de clínicas | não validado para worker distribuído |

## Guardrails preservados

- O briefing do profissional mostra **somente**: motivo da consulta, primeira ou retorno, se possui exames e quais. Cadastro, contato, histórico e observações ficam fora do briefing.
- Primeiro clique é apenas seleção; segundo clique separado confirma após revalidação da agenda. Nenhuma seleção local deve ser confundida com confirmação real.
- Cada paciente efetivamente atendido no mês conta apenas uma vez; status isolado do provedor **não é** prova de atendimento faturável.
- Falhas, assinaturas inválidas e divergências não produzem confirmação positiva por inferência. Exceções críticas exigem revisão humana.
- Os nove portões de prontidão para produção permanecem pendentes de comprovação externa e de aprovação humana.

**NÁUTILOS não foi alterado.**
