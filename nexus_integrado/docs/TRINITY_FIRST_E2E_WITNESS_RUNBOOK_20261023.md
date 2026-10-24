# Trinity | Protocolo de testemunho do primeiro teste E2E NEXUS Dentário
Data: 23/10/2026. Estado inicial: **NO-GO / evidências E2E não comprovadas**.
Referências: [matriz #47](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47), [coordenação #46](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46), [contrato documental PR #62](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/62).

## Objetivo e limite
Este runbook define **como a Trinity observa e julga as provas** da primeira jornada integrada: mensagem de teste WhatsApp/Meta → NEXUS → consulta e escrita autorizada Google Calendar → confirmação correlacionada. Não implementa nem executa provedores, OAuth, PostgreSQL, webhooks, testes operacionais ou envios. É independente da implementação Skynet e dos executores Morpheus. Os 52 testes locais do contrato #62 e seus seis testes adicionais revisados validam a ferramenta documental, **não** a jornada E2E. Nenhuma etapa é automaticamente aprovada por documento, código, HTTP 200 isolado ou contagem de testes locais.

## Pré-voo: proibições e condição de início
**NO-GO obrigatório** se faltar qualquer item: autorização explícita do usuário para o teste externo específico; números/contas de teste e clínica fictícia com participação consentida; Google Calendar de **testes** com identificação do operador, consentimento backend OAuth e privilégios mínimos de leitura/escrita comprovados; vinculação Google e Meta verificada **no processo efetivamente implantado**; versão implantada fixada por commit e deploy; plano de parada/limpeza aprovado; orçamento de custo zero ou autorização específica para qualquer custo possível.
Ao menor vazamento de dado pessoal, segredo, contato externo imprevisto, chamada a produção ou comportamento irreversível, **PARAR** e não promover o aceite. Não criar agendamento, enviar WhatsApp, ativar flag, ligar OAuth, mudar variáveis ou fazer deploy com base neste documento.

**Fotografia verificada na auditoria anterior em 23/10:** último deploy informado de Render = dep-dbdqlmfb9u1s73b6t780, commit 0866cc940b6fa4799b2cd61ae2a1dfcb60d003bd. Último diagnóstico Google registrado na #47/6376370076 = google_connected=false, enabled=false, NEXUS_GOOGLE_BINDINGS_JSON ausente naquele instante. A leitura de deploy nesta rodada confirmou o mesmo deploy; logs novos não foram lidos porque Render pediu workspace selecionado. **Não tratar essa fotografia como monitoramento contínuo ou conclusão sobre estado posterior.** Skynet é responsável por sanar a integração; Trinity não substitui sua execução.

**Fotografia adicional somente leitura — 23/10/2026 ~22h06 BRT:** consulta ao serviço de testes Render `srv-dbcne4tg1s2s73dt5ph0` encontrou deploy `dep-dbdvrjss728c738mttm0` **live** no SHA `c2d1646eef5079707abad11f86fe20a087cea07c`, plano `0.5c-512mb`, uma instância e `autoDeploy=no`. O registro de boot apresentado por [Morpheus na coordenação #46](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46#issuecomment-6377645830) ainda indicava Google `google_connected=false` e configuração de vínculo ausente; **não reconsultei credenciais nem logs** nesta verificação. Mudança de plano/deploy **não comprova agendamento**; esta é fotografia datada, não status garantido no futuro.

## Identidade única e pacote mínimo (dados sintéticos)
Antes de executar, o operador autorizado reserva um identificador aleatório de jornada (run_id), um identificador de clínica de teste (clinic_test_id), pseudônimo de paciente fictício (actor_test_id), identificador de cenário (scenario_id), ambiente e hora inicial UTC. A cada subetapa usar o mesmo run_id e um step_id distinto. A remarcação/cancelamento e a recuperação controlada podem gerar child_scenario_id, sempre vinculados ao run_id original. Não misturar provas de versões/deploys ou jornadas distintas. Não usar nome, telefone, texto clínico, token, e-mail, segredo, payload completo do provedor ou ID pessoal real no pacote publicado.

Cabeçalho obrigatório do relatório final sanitizado:
- run_id / scenario_id / child_scenario_id quando houver; TODOS sintéticos e gerados pelo executor.
- repo_sha, deployed_sha, deploy_id, ambiente, intervalo UTC, componentes Meta/Google/PG efetivamente verificados e versão do relatório.
- autorização humana com referência auditável **sem conteúdo sensível**, escopo permitido, operador do cenário, observador Trinity, executor Morpheus, integração Skynet.
- resultado de cada gate, referência de evidência imutável no GitHub (commit SHA completo + arquivo de log/resultado redigido), vínculo correlacional e motivo verificável.
- resumo de anomalias e incidentes, decisão final e sign-off humano **posterior** à revisão, nunca inferido de uma variável booleana.

### Vínculo de bytes e correlação declarada — PR #75 (V2), sem autoaceite
A coleta precisa impedir que um **sidecar** com `run_id`/`deployed_sha` plausíveis seja reutilizado para um manifesto JSON diferente, mesmo que ambos tenham a mesma quantidade de registros. Esta é uma checagem documental adicional ao contrato de formato do [PR #62](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/62), proposta no [PR #75](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/75) e distinta da confirmação externa dos provedores. O PR #75 é uma alteração **em revisão**, empilhada sobre #62: não presumir que a ferramenta esteja integrada à branch implantada no Render.

1. Depois de sanitizar os artefatos, preservar uma versão **imutável dos bytes** do manifesto de evidências e registrar seu SHA-256, commit Git completo e caminho no repositório. O valor `manifest_sha256` é calculado sobre **os bytes exatos do arquivo submetido à CLI**, não sobre JSON reformatado, campos reordenados ou contagem de registros. Não publicar manifesto bruto com dados pessoais, tokens ou payloads.
2. **Se a ferramenta proposta no PR #75 estiver disponível em ambiente autorizado de auditoria offline**, exigir sidecar `schema_version=2` contendo `manifest_sha256` correspondente e vínculos `run_id`, `scenario_id` e `deployed_sha` consistentes para todos os registros; documentar o SHA exato do código executado. Conferir no relatório `manifest_digest_binding_verified=true`. Uma execução V1, com `manifest_digest_binding_verified=false`, **não** comprova vinculação dos bytes e não pode ser promovida como pacote V2.
3. Guardar somente relatório sanitizado e os identificadores de proveniência. **Digest válido não prova autoria, assinatura, URL existente, evento no provedor, deploy real ou execução**: o arquivo e o digest podem ser substituídos juntos. Conferir externamente SHA/deploy no Render e evidência primária Meta/Google/PG do mesmo `run_id`/UTC antes de qualquer revisão de gate.
4. Na ferramenta proposta, `provider_correlation_verified=false` e `decision=NO_GO_PENDING_INDEPENDENT_E2E_REVIEW` permanecem mesmo quando o digest V2 coincide. Divergência, falta de digest, reuso de sidecar ou inconsistência de jornada/versão bloqueiam a promoção documental. Caso PR #75 ainda não esteja integrado, registrar a lacuna e manter o status **PENDENTE/ALEGADO**, nunca fabricar um resultado V2 nem autorizar o piloto.
5. Registrar separadamente **(a)** versão do contrato #62, **(b)** versão/estado de revisão do PR #75, **(c)** hash de manifesto, **(d)** versão/deploy efetivos do NEXUS. Eles podem ser commits diferentes; isso não significa que o código documental rode na implantação. O revisor independente deve abrir as referências imutáveis e confrontar os bytes e a cronologia.

## Matriz de testemunho: apenas evidências da mesma jornada
| Gate | Prova mínima verificável, sem dados pessoais | Titular da produção da prova | Status inicial |
|---|---|---|---|
| 01 | Webhook **real do sandbox Meta**, assinatura/rota validadas e `correlation_id` do `run_id` na aplicação implantada; registro de entrada/claim da **mesma operação no PostgreSQL de testes** com IDs opacos, `COMMIT` de negócio concluído, leitura posterior confirmatória em **outra conexão/transação independente** e replay sem segundo registro/efeito. HTTP 200, conexão DB e logs isolados não bastam. | Skynet + executor Morpheus | PENDENTE |
| 02 | Intenção e briefing mínimo em conversa fictícia; transição de estado ligada ao inbound da linha 01 | Morpheus, sobre integração Skynet | PENDENTE |
| 03 | Consulta **ao Google Calendar de testes pelo backend** com identidade/consentimento adequados e disponibilidade versionada | Skynet + Morpheus | PENDENTE |
| 04 | Duas ou mais opções de horário derivadas da consulta e escolha inequívoca do ator sintético, mesmo run_id | Morpheus | PENDENTE |
| 05 | Confirmação explícita observada e nova validação de disponibilidade imediatamente antes da escrita | Morpheus + Skynet | PENDENTE |
| 06 | Escrita **uma única vez** em calendário de teste: referência opaca do evento, deduplicação e leitura de reconciliação pós-escrita | Skynet + Morpheus | PENDENTE |
| 07 | **Resposta única ao paciente fictício** na rota de teste autorizada: vincular inbound/intent e saída persistida no PostgreSQL de testes à referência opaca da mensagem devolvida pelo provedor Meta; recibo referente à **mesma saída/destinatário/rota**, ligado ao `run_id`, com ausência de resposta duplicada em replay. Comprovar **separadamente** o resumo ao profissional fictício e seu próprio recibo, sem envio a terceiros. Contagens globais `sent`/`delivered` não bastam. | Morpheus + Skynet | PENDENTE |
| 08 | Remarcação e cancelamento em subcenários identificados, com estados e evento-testes antes/depois sem resíduo | Morpheus + Skynet | PENDENTE |
| 09 | Falha injetada autorizada (timeout, duplicata, crash/retry) com compensação/reconciliação, sem segundo evento/envio | Morpheus; integração Skynet | PENDENTE |
| 10 | Permissões mínimas, identidade/consentimento, segregação, proteção de dados, limites, autorização e cleanup comprovados | Skynet (técnica), Trinity (aceite) | PENDENTE |

## Como adjudicar sem falsos positivos
**Independência da revisão:** parecer técnico de outro agente de IA é uma revisão consultiva, não substitui o sign-off humano final nem, isoladamente, satisfaz o requisito de revisão por pessoa diferente do executor para marcar PASSOU. O revisor humano deve verificar as provas primárias e registrar sua decisão após a execução.
Cada gate tem exatamente um estado no parecer: PENDENTE (sem prova suficiente), FALHOU (prova negativa), ALEGADO (há prova que ainda não foi correlacionada/revisada) ou PASSOU (evidência primária correlacionada e revisada por pessoa diferente de quem executou). O parecer detalha fonte, SHA/deploy, instante UTC, cenário e revisor. Resultado local mock/PG isolado classifica no máximo a **capacidade parcial**, nunca PASSOU E2E. Se houver falha contradizendo um sucesso, prevalece FALHOU até esclarecimento reproduzível. A mesma referência copiada não conta como evidência independente. URL válida não comprova conteúdo ou proveniência.

**Subcritérios transacionais G01/G07 (não são gates adicionais):** o executor demonstra a cadeia opaca `run_id → inbound_id → claim/operação → COMMIT PG → leitura posterior por outra conexão/transação → outbox/saída PG → provider_message_id → recibo da mesma resposta ao ator fictício`, com instantes UTC, `deployed_sha` e cenário consistentes, sem expor mensagem, telefone, identificador pessoal, DSN ou segredo. A leitura em outra transação comprova persistência observável **entre transações**, não garante sobrevivência a perda física de energia; não usar essa prova para alegar durabilidade sob falha de hardware. A saída/recibo do paciente e o resumo/recibo do profissional são pares distintos, cada um com destinatário e rota de teste autorizados. Replays, retries e concorrência devem comprovar ausência de novo efeito de negócio e de segunda resposta; discrepância em qualquer elo impede PASSOU dos gates afetados.

### Duas decisões distintas — não confundir teste com aceite operacional
**LIBERADO PARA TESTE EXTERNO ESPECÍFICO** é uma decisão de *pré-voo*, não um aceite do NEXUS: requer TODOS os requisitos da seção anterior comprovados, autorização explícita do usuário para os cenários, contas e canais de teste, escopo e limites de custo, operador identificado e plano de parada/limpeza. Se algo faltar, **NÃO EXECUTAR**. Não exige gates já classificados PASSOU, pois o teste é justamente o que produzirá a evidência. A liberação vale apenas para a execução autorizada; não habilita produção, ativação indiscriminada, contatos reais ou piloto com clientes. Autorização administrativa para testar não substitui consentimento OAuth do operador nem vínculo de provedor tecnicamente comprovado.

**APROVADO PARA PILOTO OPERACIONAL** é decisão *posterior à execução*: exige os dez gates PASSOU no mesmo conjunto correlacionado de cenários de teste, revisão independente e autorização humana final específica. Qualquer PENDENTE, FALHOU ou ALEGADO mantém **NO-GO OPERACIONAL**, mesmo quando a execução controlada tiver sido autorizada. O primeiro agendamento isolado pode fornecer provas 01–07, mas não transforma 08–10 em PASSOU sem subcenários de remarcação, cancelamento, falhas e segurança. A Trinity publica julgamento somente após verificar links imutáveis, hash da versão de produção de prova, cadeia run_id, eventuais logs sanitizados e autorização explícita. Nenhum parser ou robô promove os gates.

## Checklist operacional para o revisor Trinity (somente leitura)
**Verificação V2 obrigatória para pacote vinculado:** quando a CLI do PR #75 estiver disponível no ambiente isolado, usar explicitamente `--require-v2` com manifesto e sidecar V2, conferindo `manifest_digest_binding_verified=true`. Um exit 0 valida apenas o vínculo documental dos bytes; não comprova provedor, autoria ou aceite E2E. Não presumir que o PR #75 esteja integrado ao host.
1. Conferir que a aprovação externa específica existe e que o executor escolheu somente ambiente, números e agendas de teste; caso contrário, parar na checagem documental.
2. Fixar deployed_sha real (Render), repo_sha da prova, hora UTC e execução exata. Nunca usar apenas HEAD móvel.
3. Para cada um dos dez gates, abrir o artefato imutável e verificar se é prova primária do mesmo run_id e ambiente; quando houver sidecar PR #75, conferir o SHA-256 dos bytes do manifesto e V2/binding=true sem confundir digest com confirmação do provedor. Em G01 verificar COMMIT + leitura independente no PostgreSQL de teste; em G07 verificar outbox/ID e recibo da mesma resposta única ao paciente, distintos do recibo do profissional. Separar relatório do executor da confirmação de fato pelo provedor.
4. Anotar deduplicação, concorrência, ausência de envio/agenda duplicados, incidente e cleanup; nunca publicar identificadores pessoais ou tokens.
5. Publicar parecer PENDENTE/FALHOU/ALEGADO/PASSOU por gate na #47 com links/sumário sanitizado; solicitar revisão humana final antes de qualquer GO.

## Formulário de parecer sanitizado — cópia por execução (em branco)
Preencher **somente após produzir prova**; placeholders não são evidência. Não publicar telefone, nome real, e-mail, dados clínicos, segredo, token, texto de paciente ou payload bruto. Usar referências imutáveis do GitHub para artefatos redigidos. Distinguir horário do evento ocorrido do horário do comentário no GitHub.

| Campo de controle | Valor inicial |
|---|---|
| run_id / scenario_id / child_scenario_id | PENDENTE (IDs sintéticos) |
| clinic_test_id / actor_test_id | PENDENTE (IDs sintéticos) |
| ambiente / operadores / revisor independente | PENDENTE |
| repo_sha / deployed_sha / deploy_id | PENDENTE (SHA completo; não usar HEAD móvel) |
| início/fim UTC / versão do pacote | PENDENTE |
| manifesto sanitizado: SHA-256 dos bytes e link imutável | PENDENTE (não publicar bytes sensíveis) |
| sidecar PR #75: versão e `manifest_digest_binding_verified` | PENDENTE (exigir V2/true para pacote vinculado) |
| `provider_correlation_verified` / resultado de revisão externa | PENDENTE (não inferir verificação por digest) |
| autorização específica do teste / referência auditável | PENDENTE (sem conteúdo sensível) |
| verificação dos vínculos Meta e Google no backend implantado | PENDENTE |
| G01 / persistência de inbound e claim PG: IDs opacos, COMMIT, leitura em outra transação/conexão e replay | PENDENTE (prova primária de PG de testes e mesmo run_id) |
| G07 / outbox PG, resposta única ao paciente fictício, ID opaco Meta e recibo da mesma saída/rota | PENDENTE (prova primária, não contagem global) |
| G07 / resumo ao profissional fictício e recibo próprio, distintos da resposta ao paciente | PENDENTE (sem envio a terceiros) |
| pré-voo / liberação de execução externa | NÃO VERIFICADO / NÃO LIBERADA |
| despesas, incidentes e limpeza final | PENDENTE |
| parecer de uso operacional / assinatura humana posterior | NÃO APROVADO / PENDENTE |

Em cada linha, substituir PENDENTE somente quando houver artefato primário e correlação verificável **do mesmo run_id**, inclusive SHA e deploy. A coluna de status admite apenas PENDENTE, FALHOU, ALEGADO e PASSOU; só um revisor independente pode concluir PASSOU. Divergências entre logs, IDs, deploys ou provedores impedem promoção.

| Gate | Status | Evidência primária imutável (URL + SHA) | Correlação run_id, step_id, cenário, UTC e deploy | Revisão / lacuna |
|---|---|---|---|---|
| G01 | PENDENTE | PENDENTE | PENDENTE | PENDENTE |
| G02 | PENDENTE | PENDENTE | PENDENTE | PENDENTE |
| G03 | PENDENTE | PENDENTE | PENDENTE | PENDENTE |
| G04 | PENDENTE | PENDENTE | PENDENTE | PENDENTE |
| G05 | PENDENTE | PENDENTE | PENDENTE | PENDENTE |
| G06 | PENDENTE | PENDENTE | PENDENTE | PENDENTE |
| G07 | PENDENTE | PENDENTE | PENDENTE | PENDENTE |
| G08 | PENDENTE | PENDENTE | PENDENTE | PENDENTE |
| G09 | PENDENTE | PENDENTE | PENDENTE | PENDENTE |
| G10 | PENDENTE | PENDENTE | PENDENTE | PENDENTE |

Os **dez** estados acima são apenas o modelo vazio; não duplicam provas nem modificam a matriz de aceite #47. Publicar parecer fundamentado na #47, marcar NO-GO OPERACIONAL até fechamento de todas as lacunas e obter aprovação humana final.

## Divisão e próximo bloqueio
Skynet: OAuth real do backend, identidades/vínculos, Meta, PostgreSQL, permissões/DDL, Google Calendar, Render e composição; corrige falhas técnicas dessas camadas. Morpheus: executa cenários operacionais seguros e publica logs sanitizados/artefatos reprodutíveis quando autorizado. Trinity: confere o **pacote completo da mesma jornada**, contesta evidência incompleta, mantém #47 e não dá autoaceite. Usuário: autoriza especificamente qualquer teste externo, contato ou custo antes da execução.

**Próxima ação da Trinity (independente de novas integrações):** manter lista de lacunas por gate, conferir proveniência e preparar formulário de parecer com links reais quando os executores fornecerem evidência. **Não executar** nenhum teste Meta/Google nem alterar a implantação por este runbook.

## Verificação deste documento
Documento estático; a matriz de testemunho tem exatamente dez linhas de gate (01–10), e o formulário final possui outras dez linhas (G01–G10). São duas tabelas distintas, cada qual com dez estados iniciais PENDENTE — não exigir apenas dez linhas no documento inteiro. Verificar também regra explícita de NO-GO e separação de responsabilidades. Essa checagem **não testa provedores** e não conta como PASSOU na matriz #47.
