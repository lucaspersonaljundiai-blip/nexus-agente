# NEXUS — desenvolvimento paralelo Chat + Work, seis frentes (21/10/2026)

## Limite operacional e isolamento GitHub

- **Chat**: branch `chat/nexus-six-fronts-20261021` e PR **#26** draft, com base na candidata `release/nexus-offline-pilot-candidate-20261021` (PR #25). Apenas código, testes e documentação; sem merge.
- **Work**: branch `work/hosted-demo-20261021` observada separadamente no GitHub; não alterar neste PR. A existência da branch e execução de CI não significam, por si, implantação ou autorização de piloto real.
- **Produção / main / Render / NÁUTILOS**: NÃO modificados por este conjunto de commits. Não misturar credenciais, dados ou branches sem revisão.
- Nenhuma operação real Google Agenda, WhatsApp, fatura, proposta comercial, contato ou paciente ocorreu neste trabalho do Chat.

## Alterações verificáveis nas seis frentes

### 1. Segurança, segregação e identidade

`availability_contract.py` passou a rejeitar **campos JSON duplicados em qualquer nível** e constantes não finitas em seleções com HMAC válido. Assinatura não torna ambiguidades de payload aceitáveis. `six_fronts_integrated_flow.py` verifica que o lead CRM é realmente `B2BLead`, antes de acessar `lead_id` ou aplicar vínculo assinado por clínica. Isso evita objetos arbitrários com atributos de execução e IDs fabricados.

Importante: HMAC de demonstração, credenciais de teste e alegações `authenticated_upstream` ainda **não são** MFA, OIDC ou autenticação corporativa.

### 2. Agenda, cancelamentos e recuperação de vagas

Revalidação do **primeiro clique** exige seleção com semântica única: clínica, paciente, profissional, ID e horários não podem ter chaves duplicadas, ainda que o token tenha assinatura artificialmente correta. `revalidate_slot_selection` continua uma checagem local sem escrever compromisso. A segunda confirmação explícita, releitura do provedor e gravação externa idempotente continuam requisitos separados.

Os testes integrados do conjunto `test_six_fronts_integrated_flow.py` reafirmam que decisões bloqueadas por CRM/custos não exibem enquete de vagas nem reservam dinheiro. Vagas de cancelamento continuam condicionadas à baixa efetivamente comprovada no mock.

### 3. Google/Meta e fronteiras de transporte

Nenhum webhook oficial Meta, OAuth Google, calendário real ou API de envio foi ativado aqui. O envelope assinado do primeiro clique é mais conservador diante de mensagens malformadas, e `test_signed_selection_json_canonical.py` cobre assinaturas válidas em mensagens com semântica JSON inválida.

Não tratar leitura Google como transação de agendamento nem atestado de cancelamento.

### 4. Cobrança comercial e teto de custos

`message_cost_ledger.py` agora verifica o **teto mensal imutável da clínica ANTES** de devolver o resultado idempotente de uma reserva já existente. Repetir a mesma operação com um teto diferente dá erro, sem alterar limite, reserva ou cobrança. Os testes cobrem estado reservado, liquidado, em revisão, liberado, persistência após reinício e separação entre clínica/mês.

O contrato continua **uma assinatura por clínica + franquia/excedente por paciente único atendido pelo ASSISTENTE**, incluindo atendimento sem agendamento. Não se cobra por médico, frase, clique ou quantidade de mensagens. O teto de custos Meta/IA é **interno**, não item de fatura. Nesta branch apenas simulações; nenhuma cobrança real.

### 5. Captação B2B ética

`lead_pipeline.py`: autorização de contato, diagnóstico do problema e aptidão para piloto agora são revalidados **em todas as transições relevantes**, não apenas no ponto inicial do funil. Permissão retirada bloqueia qualquer avanço; `disqualified` segue disponível para retirada definitiva. Os testes cobrem transições válidas, revogação posterior, etapas de piloto e ausência de contatos externos.

Uma assinatura fictícia de vínculo `lead_id+clínica` NÃO comprova opt-in real. Propostas só após revisão humana, com custos/hipóteses transparentes.

### 6. Experiência do paciente e briefing do profissional

`briefing_contract.py`: o resumo pronto usa só motivo da consulta, primeira/retorno, exames e **quais**. Uma resposta `Sim, tenho exames`, `Talvez` ou `Não tenho exames` no lugar do nome do exame **não** pode se passar pela descrição de um exame. O novo argumento `require_complete=True` impede liberar como pronto um briefing sem tipo da consulta ou condição dos exames esclarecidos; coleta incompleta ainda pode existir sem liberação. Campos de contato, anotações e histórico são removidos da saída resumida e ficam apenas em abas/rotas próprias.

Nada foi enviado por WhatsApp nesta branch. O fluxo de cliques precisa de revisão de UX e integração oficial Meta antes de atender pacientes.

## Regressões adicionadas nesta branch

- `tests/test_b2b_revoked_consent_transitions.py`: 23 cenários.
- `tests/test_three_field_briefing_readiness.py`: 22 cenários.
- `tests/test_signed_selection_json_canonical.py`: 20 cenários.
- Adicionados 8 cenários a `tests/test_six_fronts_integrated_flow.py`: validação tipada do lead, bloqueios ao funil/agenda/custos, nenhuma cobrança.
- `tests/test_cost_cap_replay_immutability.py`: 16 cenários.
- **Total de regressões desta branch: 89** (23+22+20+8+16), sobre base do PR #25 com 2.455 testes em 88 módulos. Confirmar número final/resultado com logs de GitHub Actions do commit mais recente; não substituir verificação por somas projetadas.

## Próximos gates reais, sob Work/revisão independente

Identidade OIDC/MFA e segurança multi-tenant de produção; OAuth Google com escopo por agenda e identidade médica; webhook Meta via HTTPS e WABA oficial; credenciais em secret vault; persistência transacional/idempotente de compromissos reais; LGPD/consentimento, segurança e auditoria; atendimento de clínica piloto consentida; backups e monitoramento; margens reais e contratos aprovados.

**Política de mudança:** manter PR #26 em draft, não fazer merge com PR #25 ou `main` e não implantar fora do sandbox sem aprovação expressa.
