# NEXUS — Rodada 3 de 10 frentes (21/10/2026)

**Classificação: protótipo offline.** Nenhuma integração Meta ou Google real, cobrança, lead contatado ou reserva efetiva foi feita nesta rodada. Não usar com pacientes reais. O produto atende clínicas de várias especialidades, não apenas odontologia.

## Artefatos e aceites de cada frente

| Frente | Modificação material | Verificação | Pendência de produção |
|---|---|---|---|
| 1. Agenda e cascata | `availability_contract.py` filtra snapshots frescos por dia/horário, rejeita vagas conflitantes e exige nova conferência | testes de concorrência lógica, vencimento, vaga removida | integração com agenda autorizada, escrita transacional real e compensação |
| 2. WhatsApp e Google | `provider_receipts.py` ingere **apenas** webhooks de status assinados com roteamento por clínica, sem enviar nada | HMAC alterado, duplicidade, ordem de status, isolamento de clínicas | autenticação oficial Meta/Google, webhook publicado, filas reais |
| 3. Segurança/LGPD | seleção inicial selada com HMAC vinculada a clínica, pessoa e slot; incidentes de status persistidos sem identidade | testes de adulteração, clínica trocada, vencimento, dados ausentes | gestão de segredos, política de retenção, resposta a titulares, auditoria de infraestrutura |
| 4. Cobrança | `clinic_economics.py` compara receita mensal por clínica com custos e margem mínima; não faturar por médico ou mensagem | custo alto, teto extrapolado, paciente excedente | preços reais de provedores, contador de recebimento autenticado, contrato comercial |
| 5. Captação | `pilot_decision.py` cruza qualificação, permissão comercial, diagnóstico e risco econômico | ausência de consentimento impede convite; sem envio real | encontrar clínicas interessadas, validação das dores e CAC |
| 6. Atendimento | `preference_prompt`, `preference_options`, `slots_for_choice` retornam menus clicáveis após agenda fornecida | prioridade por dia => horários daquele dia; por horário => dias/slots disponíveis | webhook inbound de botões, integrar ao segundo clique protegido |
| 7. Painel | `privacy_dashboard.py` suprime métricas com coortes pequenas e separa novas consultas de antecipações | baixo volume oculta, contagem não duplicada | autorizações por clínica e visualização web integrada |
| 8. Testes | `scripts/run_test_shards.py` executa todos `test*.py` e `teste*.py`; novo GitHub Workflow preparado | teste de regressão local em seis grupos | verificar execução CI GitHub na branch/PR |
| 9. Comercial | regra de convite apenas para demonstração fictícia com diagnóstico e orçamento aprovado; nenhum piloto é ativado | checagens de opt-in e custo | entrevistas com gestores e preços medidos |
| 10. Escalabilidade | ledger SQLite com transação de lote e índices por clínica, filas de revisão de eventos inconsistentes | deduplicação e persistência de incidentes | PostgreSQL ou equivalente, worker isolado e observabilidade distribuída |

## Regras de produto preservadas

1. **Um plano por clínica**, franquia de pessoas únicas efetivamente atendidas no mês; mensagens extras não alteram o número de pacientes. A confirmação de `delivered/read` isolada **não** comprova paciente elegível para faturamento: exige vínculo autenticado com mensagem de serviço e paciente, fora do ledger de status.
2. A pergunta de preferência vem imediatamente após a consulta da agenda: `dia`, `horário` ou `sem preferência`.
3. A escolha inicial **não agenda**. Revalidar sempre a agenda e solicitar a **confirmação explícita em segundo clique**, por fluxo protegido. `revalidate_slot_selection` apenas garante validade de uma seleção, não executa essa confirmação.
4. O briefing do profissional contém exclusivamente motivo da consulta, primeira consulta/retorno e se possui exames/quais. Nome, histórico, contatos e anotações ficam em outras áreas com permissão.
5. Em falha ambígua de envio ou status contraditório, encaminhar para revisão; nunca inferir entrega nem reenviar automaticamente.
6. Dados dos testes são exclusivamente fictícios. Nenhuma mensagem nem agenda externa foi modificada.

## Pendências e controles

- As funções de agenda recebem fotografias fornecidas pelo chamador. **Não provam** que foram obtidas de uma agenda real nem que estão livres no momento da confirmação.
- O registro de status assinado não interpreta mensagens recebidas do paciente. A integração real deve validar contextos, IDs de mensagens, autenticar assinaturas, associar permissões e aplicar idempotência externa.
- O ledger SQLite funciona localmente; concorrência e durabilidade multi-worker precisam ser demonstradas no banco de produção e em testes de falha.
- Status `manual_review_required` não libera automaticamente incidente nem cobrança.
- Os avisos históricos `ResourceWarning: unclosed database` permanecem nos módulos legados; não foram resolvidos nesta rodada.
- Um resultado `OK` de testes offline é necessário mas insuficiente para segurança e disponibilidade em produção.

## Proposta de piloto fictício supervisionado

**Entrada:** uma clínica interessada e consentindo com diagnóstico, especialidade/durações/restrições fictícias, agenda separada de testes autorizada. **Critérios de teste:** os botões de preferência correspondem às vagas conferidas; seleção vencida ou em conflito recusa; o segundo clique somente cria evento após nova leitura; o profissional recebe briefing estrito; cancelamento e duas antecipações não são contabilizados como três novos agendamentos; rollback e reconciliação mantêm consistência.

**Portões obrigatórios para pacientes reais:** contrato com operador/controlador, base legal e retenção LGPD, autorização por clínica e profissional, segurança de credenciais, WhatsApp oficial, calendário real com consentimento e escopos mínimos, teste de revogação, backups restaurados, alertas, observabilidade, cancelamento emergencial, processo de revisão humana e aprovação formal. Não executar com pacientes até demonstrar cada portão.
