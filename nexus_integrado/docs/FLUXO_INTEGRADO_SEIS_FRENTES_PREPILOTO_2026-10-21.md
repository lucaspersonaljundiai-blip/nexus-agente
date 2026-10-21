# NEXUS — Fluxo integrado das seis frentes e painel gerencial fictício

Data: 21 de outubro de 2026. Consolidação no PR #25, branch `release/nexus-offline-pilot-candidate-20261021`. Alterações offline, sem contato, agendamento ou faturamento real.

## Diagnóstico: módulos prontos para teste, mas decisões desarticuladas

O NEXUS já possuía verificações individuais de autorização do profissional, agenda fictícia, cobrança interna, qualificação B2B, seis frentes e relatório financeiro. A ausência de um **coordenador que recompute conjuntamente essas decisões** criava risco de um demonstrador considerar a agenda apta e oferecer enquetes apesar de orçamento indisponível, briefing incompleto ou contato empresarial sem opt-in. Uma mensagem não pode receber autoridade de envio a partir de um sinal de outro módulo.

## Entrega 1 — Integração funcional da decisão

`nexus_adaptacao/six_fronts_integrated_flow.py` oferece `assess_integrated_six_fronts_offline`, que usa **o código existente** para recalcular:
1. Pré-piloto financeiro/comercial/agenda do `five_fronts_preflight`, com catálogo de preços apenas **hipotético**.
2. Verificação de UX/privacidade `six_fronts_demo_gate`: briefing com exatamente **motivo da consulta, primeira consulta ou retorno, exames e quais**, nunca cadastro/contato/histórico e observações nesse resumo. Detalhes permanecem em abas separadas.
3. Regra B2B de opt-in e qualificação `assess_fictional_b2b_demo`. A aprovação comercial para demonstração nunca significa consentimento para falar com um paciente.
4. Regra de atendimento `assess_fictional_patient_offer`: sessão atestada, clínica correta, autorização de contato ao paciente, disponibilidade do mock, orçamento mensal **interno** e preferência por dia/horário/sem preferência.

Somente quando tudo está liberado para **análise humana de demonstração fictícia**, a função devolve uma enquete. Se um controle falhar, o resultado tem somente códigos de bloqueio sem conteúdo clínico, e **nenhuma** opção. A função não autentica por conta própria: identidade/sessão e autorização prévia ainda são declarações do runtime confiável. Não reserva gasto, não gera mensagem, não toca Google, não agenda e não fatura.

**Observação importante:** a porta de entrada combinada exige papel `owner` ou `manager`, pois inclui decisão comercial e margem; o profissional e recepcionista podem continuar usando, via autorização adequada, suas interfaces **separadas** sem acesso ao relatório gerencial.

## Entrega 2 — Painel administrativo agregado

`nexus_adaptacao/integrated_offline_dashboard.py` oferece `read_six_fronts_offline_clinic_dashboard` para dono/gestor fictício autenticado externamente. Reutiliza:
- `guarded_dashboard`, com isolamento da clínica e supressão de grupos muito pequenos para evitar exposição de resultados individuais;
- `preview_reconciled_month_close`, com quantidade **única** de pacientes de serviço por clínica/mês, previsão de receita do plano, custo interno de mensagens e bloqueios por envio reservado, incerto ou teto ultrapassado.

Relatório sem identificadores de pacientes ou exames. Indicadores de baixa amostragem, contagem de pacientes e estimativa de receita são suprimidos juntos. O fechamento retorna `ready_for_human_review` apenas quando todos os controles passarem — **não é emissão de fatura, débito ou faturamento real**. Valores e contagens são exemplos de teste, não preços aprovados.

## Seis frentes

| Frente | Participação na integração |
|---|---|
| Segurança | Isolamento por clínica e papel, sessão atestada, pausa, controle contra vazamento do briefing e relatórios somente agregados |
| Agenda | Enquetes de dia/hora, origem `offline_mock`, proteção de vaga liberada, releitura e segundo clique obrigatórios |
| Integrações | Interfaces entre módulos coordenadas; Google OAuth/Meta Business oficiais continuam operações externas pendentes |
| Custos e cobrança | Orçamento interno por mensagem versus receita comercial **por clínica e pacientes distintos atendidos**; reconciliação segura |
| Captação B2B | Lead qualificado, contato empresarial autorizado e margem projetada, sem mensagens externas |
| Experiência paciente/profissional | Enquetes de um clique, resumo clínico com **três perguntas**, histórico em outra aba, métricas gerenciais sem informação clínica |

## Testes automatizados

- `tests/test_six_fronts_integrated_flow.py`: **30 testes** de módulo integrado com planos, lead, profissional, agenda, ledger SQLite, consentimentos, preferências, falhas e ausência de efeitos colaterais.
- `tests/test_integrated_offline_dashboard.py`: **20 testes** de fechamento mensal, faturamento por pacientes únicos e não por mensagens, grupos pequenos, permissão de acesso e confidencialidade.
- Executar `cd nexus_integrado && python scripts/run_test_shards.py`. O total de testes deve ser confirmado pelo GitHub Actions da branch candidata.

## Não concluído e dependências do Work

**Nenhum atendimento real foi ativado nesta etapa.** O código NÃO fornece endpoint administrativo público nem API de integração real. É necessário ao Work configurar com autorização e segurança: OAuth próprio por clínica do Google, Meta Business Cloud API e webhook HTTPS, segredos em ambiente privado, sincronização real e proteção de concorrência na escrita, banco e backups, LGPD, monitoramento e piloto end-to-end de contas fictícias. Não copiar credenciais ao GitHub.

Os nove gates externos de `pilot_readiness.py` permanecem pendentes. Não alterar `main`, Render ou NÁUTILOS como efeito colateral deste trabalho.
