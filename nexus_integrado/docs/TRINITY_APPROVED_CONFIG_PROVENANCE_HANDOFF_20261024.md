# Trinity | Fonte aprovada de configuração clínica — decisão proposta para revisão

**Data:** 24/10/2026. **Escopo:** critério de aceite e handoff não operacional do PR #87. **Status:** PROPOSTA, não aprovação da clínica nem fonte confiável já existente. Respondendo ao bloqueio da Skynet em [PR87/6383078832](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/87#issuecomment-6383078832). Sem mudanças em OAuth, Meta, PostgreSQL, ChangeStore, Google ou runtime.

## Autoridade de negócio distinta da infraestrutura

A política de serviço (duração, buffers, profissionais, unidades e regras de agendamento) só pode virar **aprovada** mediante ação **explícita e auditável de representante da clínica com competência administrativa** para o escopo. Uma conta conectada ao Google, uma permissão de leitura Calendar, a assinatura Meta, o próprio worker headless e o campo `permission_version` **não são aprovação da política**. A clínica deve indicar previamente quem pode aprovar/retirar cada configuração; papel/permissão precisam ser conferidos por infraestrutura confiável no instante da aprovação. Na clínica fictícia do piloto, o responsável pode nomear um operador fictício autorizado, mas precisa produzir prova de aprovação supervisionada; não inventar aceite nem inferir dos fixtures.

**Regra default-deny:** sem identidade do aprovador validada, sem snapshot imutável aprovado, sem vínculo ao escopo e sem revisão vigente, **não emitir oferta de CREATE autorizável**. Não aceitar `buffer=0` ou versão `schedule_version` como substitutos. As operações existentes de calendário podem continuar desligadas/diagnósticas.

## Snapshot canônico imutável proposto (origem da política, não journal de bookings)

A Skynet escolhe a implementação e os controles de acesso da fonte, evitando um terceiro journal de ocupação. Cada revisão aprovada de política deve poder ser lida de modo independente por referência interna estável; a especificação sugere os campos:

- **Escopo:** `clinic_id`, `service_id`, `professional_id`, `unit_id` e eventual regra explícita de precedência de escopo; duração e zona quando aplicáveis.
- **Conteúdo protegido:** `buffer_before_seconds`, `buffer_after_seconds` como inteiros não negativos em limites pactuados, demais restrições relevantes de agenda/procedimento e versão do schema da política.
- **Identidade da revisão:** `source_ref` estável, `revision` monotônica **dentro do escopo**, `config_digest` do conteúdo canônico completo (incluindo escopo, regras, revisão e `source_ref` conforme versão definida). Não usar digest como assinatura, grant ou prova de origem.
- **Aprovação:** `approval_event_ref` único, `approver_ref` opaco, versão/permissão administrativa consultada no evento, `approved_at` por relógio servidor, `effective_from`, `superseded_at/revoked_at` e referência à trilha de auditoria imutável. Rejeitar autoaprovação por canal do paciente ou worker.
- **Imutabilidade:** nunca editar os bytes da revisão aprovada após emissão de oferta; alteração gera nova revisão, mantendo a anterior para auditoria de reservas preexistentes. Registro de revogação não apaga histórico.

A política de buffers não deve herdar a versão de permissão de leitura do calendário. Uma alteração do horário no Google não equivale à aprovação clínica de novos buffers.

## Protocolo de ligação às ofertas e à confirmação

1. Durante construção de **Fonte A**, Skynet lê em fonte autenticada a revisão aprovada e vigente **para o escopo exato**, registra `source_ref`, `revision`, `config_digest`, buffers e referência à oferta. A oferta só pode ser considerada enviável após a revisão aprovada, mas envio e recibos pertencem à frente de integração.
2. Durante confirmação **Fonte B**, fazer **nova leitura independente e confiável** do registro aprovado e do estado de revogação, vinculando à **mesma revisão** apresentada. Se foi revogada, expirou, mudou escopo/política ou é ambígua, rejeitar/expirar oferta e preparar nova oferta; não trocar buffers silenciosamente. O lock/snapshot de ocupação real segue a lógica CREATE↔ChangeStore sob responsabilidade Skynet/Morpheus.
3. A confirmação durável deve vincular `offer_ref` + `source_ref` + `revision` + `config_digest` + `command_sha256` + ingresso autenticado. O worker headless exige autorização delegada atual e Google WRITE separados.
4. Reservas anteriormente confirmadas preservam a revisão original para cálculo histórico/auditoria, inclusive se a política tiver sido substituída; não promover automaticamente operações novas com política revogada. Ambiguidade/COMMIT incerto implica `unknown`/reconciliação; não liberar ocupação nem tentar POST.

## Incremento verificável do auditor estrutural Trinity

O checker `trinity_confirmation_review_contract.py` já comparava `revision`, `config_digest` e buffers dos documentos sintéticos. **Agora a oferta deve trazer `policy_source_ref` e coincidir com `policy.source_ref`**. A fixture e os testes novos rejeitam ponteiro divergente; também demonstram que dois documentos fabricados podem compartilhar `source_ref` inventado e SHA-256 recalculado e, ainda assim, passar auditoria. **Apenas a fonte administrativa confiável e leitura de origem independente podem conferir autoridade.** Este auditor nunca faz isso nem retorna permissão/consentimento.

### Aceite proposto para a implementação (ainda não executado)

| Cenário com fonte administrativa confiável | Resultado obrigatório |
| --- | --- |
| Aprovador legitimamente autorizado + revisão vigente + oferta/CONFIRMAR ligados | Pode seguir para outros gates, nunca autoriza Google WRITE sozinho |
| Snapshot sem aprovação ou com aprovador não autorizado | Sem oferta autorizável e sem claim |
| `source_ref`, escopo, revisão, digest ou buffers divergentes | Rejeição, sem correção implícita |
| Política alterada após oferta / revogada antes do CONFIRMAR | Oferta invalidada ou exige nova aprovação/oferta |
| Versão de leitura Calendar usada como revisão de política | Rejeição |
| Replay de confirmação com política ou paciente distintos | Rejeição/idempotência segura |
| ACK de COMMIT incerto | `unknown` + reconciliação, sem WRITE automático |

**Responsáveis:** Trinity define critérios e avalia evidências; **Skynet** decide/implementa custódia, ACL do aprovador, snapshots, leituras autenticadas e integração Google/Meta/PG; **Morpheus** verifica compatibilidade dos fluxos de oferta/ChangeStore e executa teste operacional autorizado. A clínica/responsável humano tem de **aprovar o conteúdo real da política** antes do uso; nenhum agente presume essa decisão.

**Limite de prova:** este documento e os testes Trinity são desenho/auditoria offline, não aprovação da clínica, fluxo Meta, banco PostgreSQL, autorização Google, deploy ou prova E2E. A matriz #47 permanece NO-GO até jornada correlacionada e evidências sanitizadas reais.
