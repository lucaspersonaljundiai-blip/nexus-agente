# Trinity | Protocolo de testemunho do primeiro teste E2E NEXUS Dentário
Data: 23/10/2026. Estado inicial: **NO-GO / evidências E2E não comprovadas**.
Referências: [matriz #47](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47), [coordenação #46](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46), [contrato documental PR #62](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/62).

## Objetivo e limite
Este runbook define **como a Trinity observa e julga as provas** da primeira jornada integrada: mensagem de teste WhatsApp/Meta → NEXUS → consulta e escrita autorizada Google Calendar → confirmação correlacionada. Não implementa nem executa provedores, OAuth, PostgreSQL, webhooks, testes operacionais ou envios. É independente da implementação Skynet e dos executores Morpheus. Os 52 testes locais do contrato #62 e seus seis testes adicionais revisados validam a ferramenta documental, **não** a jornada E2E. Nenhuma etapa é automaticamente aprovada por documento, código, HTTP 200 isolado ou contagem de testes locais.

## Pré-voo: proibições e condição de início
**NO-GO obrigatório** se faltar qualquer item: autorização explícita do usuário para o teste externo específico; números/contas de teste e clínica fictícia com participação consentida; Google Calendar de **testes** com identificação do operador, consentimento backend OAuth e privilégios mínimos de leitura/escrita comprovados; vinculação Google e Meta verificada **no processo efetivamente implantado**; versão implantada fixada por commit e deploy; plano de parada/limpeza aprovado; orçamento de custo zero ou autorização específica para qualquer custo possível.
Ao menor vazamento de dado pessoal, segredo, contato externo imprevisto, chamada a produção ou comportamento irreversível, **PARAR** e não promover o aceite. Não criar agendamento, enviar WhatsApp, ativar flag, ligar OAuth, mudar variáveis ou fazer deploy com base neste documento.

**Fotografia verificada na auditoria anterior em 23/10:** último deploy informado de Render = dep-dbdqlmfb9u1s73b6t780, commit 0866cc940b6fa4799b2cd61ae2a1dfcb60d003bd. Último diagnóstico Google registrado na #47/6376370076 = google_connected=false, enabled=false, NEXUS_GOOGLE_BINDINGS_JSON ausente naquele instante. A leitura de deploy nesta rodada confirmou o mesmo deploy; logs novos não foram lidos porque Render pediu workspace selecionado. **Não tratar essa fotografia como monitoramento contínuo ou conclusão sobre estado posterior.** Skynet é responsável por sanar a integração; Trinity não substitui sua execução.

## Identidade única e pacote mínimo (dados sintéticos)
Antes de executar, o operador autorizado reserva um identificador aleatório de jornada (run_id), um identificador de clínica de teste (clinic_test_id), pseudônimo de paciente fictício (actor_test_id), identificador de cenário (scenario_id), ambiente e hora inicial UTC. A cada subetapa usar o mesmo run_id e um step_id distinto. A remarcação/cancelamento e a recuperação controlada podem gerar child_scenario_id, sempre vinculados ao run_id original. Não misturar provas de versões/deploys ou jornadas distintas. Não usar nome, telefone, texto clínico, token, e-mail, segredo, payload completo do provedor ou ID pessoal real no pacote publicado.

Cabeçalho obrigatório do relatório final sanitizado:
- run_id / scenario_id / child_scenario_id quando houver; TODOS sintéticos e gerados pelo executor.
- repo_sha, deployed_sha, deploy_id, ambiente, intervalo UTC, componentes Meta/Google/PG efetivamente verificados e versão do relatório.
- autorização humana com referência auditável **sem conteúdo sensível**, escopo permitido, operador do cenário, observador Trinity, executor Morpheus, integração Skynet.
- resultado de cada gate, referência de evidência imutável no GitHub (commit SHA completo + arquivo de log/resultado redigido), vínculo correlacional e motivo verificável.
- resumo de anomalias e incidentes, decisão final e sign-off humano **posterior** à revisão, nunca inferido de uma variável booleana.

## Matriz de testemunho: apenas evidências da mesma jornada
| Gate | Prova mínima verificável, sem dados pessoais | Titular da produção da prova | Status inicial |
|---|---|---|---|
| 01 | Webhook **real do sandbox Meta**, assinatura/rota validadas e correlation_id do run_id na aplicação implantada | Skynet + executor Morpheus | PENDENTE |
| 02 | Intenção e briefing mínimo em conversa fictícia; transição de estado ligada ao inbound da linha 01 | Morpheus, sobre integração Skynet | PENDENTE |
| 03 | Consulta **ao Google Calendar de testes pelo backend** com identidade/consentimento adequados e disponibilidade versionada | Skynet + Morpheus | PENDENTE |
| 04 | Duas ou mais opções de horário derivadas da consulta e escolha inequívoca do ator sintético, mesmo run_id | Morpheus | PENDENTE |
| 05 | Confirmação explícita observada e nova validação de disponibilidade imediatamente antes da escrita | Morpheus + Skynet | PENDENTE |
| 06 | Escrita **uma única vez** em calendário de teste: referência opaca do evento, deduplicação e leitura de reconciliação pós-escrita | Skynet + Morpheus | PENDENTE |
| 07 | Resumo para profissional fictício na rota de teste autorizada, com recibo/correlação, sem envio para terceiro | Morpheus + Skynet | PENDENTE |
| 08 | Remarcação e cancelamento em subcenários identificados, com estados e evento-testes antes/depois sem resíduo | Morpheus + Skynet | PENDENTE |
| 09 | Falha injetada autorizada (timeout, duplicata, crash/retry) com compensação/reconciliação, sem segundo evento/envio | Morpheus; integração Skynet | PENDENTE |
| 10 | Permissões mínimas, identidade/consentimento, segregação, proteção de dados, limites, autorização e cleanup comprovados | Skynet (técnica), Trinity (aceite) | PENDENTE |

## Como adjudicar sem falsos positivos
Cada gate tem exatamente um estado no parecer: PENDENTE (sem prova suficiente), FALHOU (prova negativa), ALEGADO (há prova que ainda não foi correlacionada/revisada) ou PASSOU (evidência primária correlacionada e revisada por pessoa diferente de quem executou). O parecer detalha fonte, SHA/deploy, instante UTC, cenário e revisor. Resultado local mock/PG isolado classifica no máximo a **capacidade parcial**, nunca PASSOU E2E. Se houver falha contradizendo um sucesso, prevalece FALHOU até esclarecimento reproduzível. A mesma referência copiada não conta como evidência independente. URL válida não comprova conteúdo ou proveniência.

**GO para o piloto controlado** exige todos os dez gates PASSOU no escopo testado e autorização humana registrada. Qualquer PENDENTE, FALHOU ou ALEGADO mantém NO-GO. O primeiro agendamento isolado pode fornecer provas 01–07, mas não transforma 08–10 em PASSOU sem subcenários de remarcação, cancelamento, falhas e segurança. A Trinity publica julgamento somente após verificar links imutáveis, hash da versão de produção de prova, cadeia run_id, eventuais logs sanitizados e autorização explícita. Nenhum parser ou robô promove os gates.

## Checklist operacional para o revisor Trinity (somente leitura)
1. Conferir que a aprovação externa específica existe e que o executor escolheu somente ambiente, números e agendas de teste; caso contrário, parar na checagem documental.
2. Fixar deployed_sha real (Render), repo_sha da prova, hora UTC e execução exata. Nunca usar apenas HEAD móvel.
3. Para cada um dos dez gates, abrir o artefato imutável e verificar se é prova primária do mesmo run_id e ambiente; separar relatório do executor da confirmação de fato pelo provedor.
4. Anotar deduplicação, concorrência, ausência de envio/agenda duplicados, incidente e cleanup; nunca publicar identificadores pessoais ou tokens.
5. Publicar parecer PENDENTE/FALHOU/ALEGADO/PASSOU por gate na #47 com links/sumário sanitizado; solicitar revisão humana final antes de qualquer GO.

## Divisão e próximo bloqueio
Skynet: OAuth real do backend, identidades/vínculos, Meta, PostgreSQL, permissões/DDL, Google Calendar, Render e composição; corrige falhas técnicas dessas camadas. Morpheus: executa cenários operacionais seguros e publica logs sanitizados/artefatos reprodutíveis quando autorizado. Trinity: confere o **pacote completo da mesma jornada**, contesta evidência incompleta, mantém #47 e não dá autoaceite. Usuário: autoriza especificamente qualquer teste externo, contato ou custo antes da execução.

**Próxima ação da Trinity (independente de novas integrações):** manter lista de lacunas por gate, conferir proveniência e preparar formulário de parecer com links reais quando os executores fornecerem evidência. **Não executar** nenhum teste Meta/Google nem alterar a implantação por este runbook.

## Verificação deste documento
Documento estático; verificação local de estrutura exige exatamente dez linhas de gate (01–10), dez estados iniciais PENDENTE, uma regra explícita de NO-GO e separação de responsabilidades. Essa checagem **não testa provedores** e não conta como PASSOU na matriz #47.
