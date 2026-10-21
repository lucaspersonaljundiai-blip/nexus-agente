# Assistente NEXUS — quadro de execução integrado em 10 frentes

**Referência:** 20/10/2026. **Produto:** Assistente NEXUS para Clínicas de Atendimento Especializado. **Ambiente:** código offline e dados fictícios. **Regra:** não liberar uso com pacientes reais nem assumir que APIs externas estão conectadas.

## Inventário de versões — não regredir

- GitHub `lucaspersonaljundiai-blip/nexus-agente` no commit `1fdd98a`: origem NEXUS WhatsApp Sandbox, 1.231 testes registrados. Work realizou importação, não repetiu todos os testes.
- Biblioteca Projeto Nexus, pacote `Assistente_NEXUS_Cobranca_Por_Clinica_1321_Cobertura_2026-10-20.zip`: inclui adições de 1.257/1.280 + 41 testes de cobrança, com **1.321 de cobertura aritmética/documentada**, não evidência de execução integral simultânea.
- Esta rodada preserva o pacote mais recente, acrescenta módulos de simulação financeira, indicadores agregados, verificação de gates e qualificação B2B. O número de testes executados desta rodada deve constar no relatório próprio.
- **Não sobrescrever `main` com o pacote 1.231 nem publicar versão antiga como produto.** Conciliar diferença de arquivos e revisar antes de substituir a versão vigente.

## Matriz por frente

| # | Frente | Feito e reaproveitado | Entrega desta rodada | Critério de aceite de produção |
|---|---|---|---|---|
| 1 | Motor de agenda | Booking, cancelamento, antecipação, cascata e revalidação simulados | Regras de aceite e métricas que não confundem antecipação com consulta adicional | Corridas concorrentes, falhas, fusos, recursos e conflito externo validados com provedor real controlado |
| 2 | WhatsApp e Google | Sandbox, gate Google de leitura, confirmação simulada em 2 cliques | Contrato de interfaces, tratamento de webhooks e plano de implantação por clínica | OAuth próprio + WhatsApp oficial autenticado + confirmação real autorizada |
| 3 | Segurança/LGPD | Consentimentos, RBAC local, pausa e revisão | `pilot_readiness.py`: gates exigentes, expiração e bloqueio de operação | Auditoria, backups restaurados, retenção, incidentes e aprovação humana |
| 4 | Cobrança | `billing.py` e 41 testes prévios de cobrança | `financial_scenarios.py`: receita, provedor, IA, impostos estimados, margem e cenários | Custos medidos, política de contestação, faturamento e contrato aprovado |
| 5 | Aquisição | Programa Parceiro Fundador definido em hipótese | `lead_qualification.py`: escore conservador sem contatos externos | Funil baseado em permissões e pilotos reais contratados |
| 6 | Atendimento inteligente | `preference_polls.py`, `whatsapp_confirmation.py`, `briefing_view.py` | Contrato detalhado de enquetes e separação do briefing | Testes de UX e acessibilidade com clínica e pacientes fictícios |
| 7 | Painel | `dashboard.py` e tela HTML local | `aggregate_metrics.py`: ocupação, cancelamento recuperado, conversão e interrupções | API autenticada, dados auditáveis por clínica, bloqueio entre tenants |
| 8 | Testes | Suites históricas e atuais preservadas | `tests/test_ten_workstreams.py` + matriz de regressão | CI com testes completos, segurança, carga e integração monitorada |
| 9 | Comercial | Premissa de assinatura por unidade e paciente único atendido | Roteiro de entrevista, score e experimento de precificação | Evidência de disposição de pagamento, custos reais e contratos consentidos |
| 10 | Escala | SQLite para demonstrador, filas/outbox simulado | Plano de persistência multi-tenant, isolamento e observabilidade | Migração, índices, recuperação e testes de concorrência em ambiente semelhante à produção |

## Priorização — ondas e dependências

### Onda A: preservar segurança e caminho crítico
1. Definir **uma fonte de verdade** de código; importar a versão mais recente para branch de integração com comparação e revisão de conteúdo.
2. Backend HTTPS isolado de demonstração, sem credenciais reais publicadas.
3. Definir contratos de domínio (`clinic_id`, `calendar_id`, `message_id`, `patient_token` pseudonimizado, `correlation_id`).
4. Conectar provedores em sandbox oficial, com consentimento, autenticação e verificações de duplicidade.
5. Executar teste ponta a ponta **fictício**: interesse → preferência → opções revalidadas → clique → confirmação independente → escrita autorizada → reconciliação.

### Onda B: produto e monetização, em paralelo à Onda A
6. Medir custos reais por categoria de mensagens e consumo de IA, sem cobrar do cliente por palavra/consulta.
7. Testar planos por clínica e excedente por pessoa distinta atendida; preparar aviso de consumo de franquia (80%, 100%, >100%).
8. Fazer entrevistas opt-in com gestores; segmentar capacidade de agenda e dor real.
9. Preparar painel de uso e de economia de horários, sem dados clínicos no painel financeiro.

### Onda C: piloto supervisionado e expansão
10. Testar um piloto com dados fictícios junto à clínica, depois autorização jurídica/operacional separada antes de qualquer dado real.
11. Documentar atendimento humano de exceções, incidentes, indisponibilidade, backup/restauração.
12. Só então testar produção limitada e escalabilidade por clínica.

## Regras fixas do produto

- Assinatura **por clínica**, não por profissional. Planos variam por número de **pessoas únicas atendidas pelo NEXUS** em cada mês (mesmo sem agendamento); mensagens adicionais para a mesma pessoa no mesmo mês não geram novas unidades faturáveis. Confirmar prova de entrega antes de contabilizar.
- Profissional faz parte do contrato da clínica, não da franquia de pacientes. Nenhum dado de exames, nome, telefone ou motivo clínico nos registros financeiros.
- Briefing ao profissional tem **exatamente três itens**: (1) motivo, (2) primeira consulta ou retorno, (3) possui exames? quais? Demais informações exclusivamente em seções separadas.
- Após verificar a agenda, perguntar na mesma mensagem se existe preferência de dia ou horário. Prioridade por dia → enquete com horários disponíveis naquele dia. Prioridade por horário → enquete com dias que dispõem daquele horário. Enquetes também para o profissional sempre que aplicável.
- Uma seleção de opção **não equivale** a confirmação do agendamento. Confirmar em passo separado; checar disponibilidade novamente, registrar uma única consulta e tratar conflitos de maneira conservadora.
- Nunca prometer garantias de entrega exatamente uma vez se o provedor externo não as provar; envio incerto exige revisão humana, sem reenvio automático potencialmente duplicado.

## Estado verificável nesta rodada

- Módulos novos offline, sem acesso a Meta, Google, Render, contas clínicas ou pacientes reais.
- Testes locais novos e direcionados são evidência apenas dos módulos executados, não de certificação de produção.
- Um relatório separado registra contagens executadas. O gate de produção retorna sempre `production_authorized=False`; toda liberação exige aprovação humana e evidência dos fornecedores.
