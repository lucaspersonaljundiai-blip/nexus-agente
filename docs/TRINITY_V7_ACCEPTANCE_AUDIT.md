# Trinity — auditoria independente da experiência e elegibilidade dos áudios V7

## Corte Trinity — 17/11/2026, ~17h BRT | diferença entre API aceita e áudio entregue

**Achado novo em leitura independente da PR #300, HEAD `16ec1a58` (não é incidente operacional observado):** a máquina V7 chama `acknowledge(..., outcome='accepted')` imediatamente após aceite síncrono da API Meta em `v7_pg_conversation.py`. No modelo `v7_conversation.py`, esse aceite permite avançar da fase de áudio para a próxima pergunta (ou aplicar escolha rápida já guardada). O fluxo `v7_private_flow.py` exige `ACCEPTED` para `lookup_audio` antes de ofertar horários. Entretanto, o callback `v7_questionnaire_wsgi.py` retorna `STATUS_IGNORED_NO_OPERATION` para status assíncronos válidos da Meta; portanto um status posterior `failed` do áudio **não reconcilia nem bloqueia a progressão já efetuada**. A string final do driver, `V7_COMPLETE_META_ACCEPTED`, informa corretamente aceite, não entrega.

**Risco de experiência, não prova de falha real:** se Meta aceitar o áudio de uma etapa e depois reportar falha de entrega, a pergunta/etapa seguinte pode avançar mesmo sem o áudio recebido. Isso difere da especificação de [`V7_ROTEIRO_SOLO.md`](https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/work/v7-conversational-test-20261117/docs/V7_ROTEIRO_SOLO.md), que prevê bloquear avanço quando o áudio falha. Não há evidência de `failed` V7 nem de envio V7; o status atual continua **sem START, SEND ou CREATE V7 comprovados**. O teste atual de status no PostgreSQL comprova justamente que notificações não movimentam o estado, e **não** cobre a regressão «aceite síncrono → falha assíncrona do áudio → avanço».

**Pedido técnico delimitado ao dono da PR #300 (Skynet/NEO):** (1) executar caso negativo *simulado*, com áudio `accepted` seguido de status `failed`, e documentar se há ou não avanço; (2) decidir e implementar, se necessário na branch técnica, reconciliação/fail-closed compatível com ausência de retry automático e ACK durável; (3) durante reteste autorizado, conferir pelo painel as entregas *por estágio* e no aparelho a ordem real, sem assumir que `ACCEPTED` ou `DELIVERED` signifique áudio ouvido. Trinity não tocará o receptor/runtime, nem acrescentará gate artificial pré-START.

**Verificação realizada:** 10/10 predicados de inspeção estática passaram nos seis arquivos GitHub do HEAD técnico (modelo `09247d3e`, outbox `0ebca356`, ingresso `0d3becd1`, fluxo `ee5f373c`, driver `2e46fe2f` e testes `8c65de49`). Essas verificações **não são execução Python, teste simulado com status Meta, CI ou E2E**. Nenhuma ação em Meta, Google, PG, Render ou produção.

## Atualização objetiva — 17/11/2026, ~16h BRT (substitui bloqueios operacionais históricos)

**Corte de fontes conferidas:** PR [#300](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/300) OPEN/DRAFT no HEAD `16ec1a58a54abf70b5151fcd60cbd9c45fe883e4`; `docs/V7_PREPARACAO_STATUS.md` blob `8baa6280a15c145b2c2cdb1c8889a5aae4a60c3b`. Este quadro prevalece sobre descrições antigas da PR #300 que ainda mencionam *token Meta 401 e upload não efetuado*. **Não mudar branches/código de Skynet/NEO a partir desta auditoria.**

**Avanços reportados pelo executor na fonte técnica, não reexecutados pela Trinity:** renovação Meta concluída no mesmo aplicativo e escopos autorizados; `V6ExclusiveMetaLine.verify=True`; upload privado de 10 áudios editados + 1 imagem com `V7_APPROVED_ASSETS_READY 11` e `WHATSAPP_MESSAGES_SENT 0`; migração PostgreSQL V7 aditiva aplicada. Testes GitHub com PostgreSQL descartável tiveram sucesso, **mas não equivalem a envio/conversa real V7**. A própria fonte ainda declara **sem START V7, sem WhatsApp V7 e sem CREATE V7**. Pendências operacionais explicitadas: preflight Google/política e horário livre, montagem pública V7, autorização operacional finita e reteste no aparelho. [Documento técnico no HEAD da PR #300](https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/work/v7-conversational-test-20261117/docs/V7_PREPARACAO_STATUS.md).

**Readback independente Render (somente metadados):** serviço público V6 FREE com deploy de limpeza `dep-dbu8geu8bjmc73ass05g` `live`; **worker privado pago** `nexus-admin-terminal-temporario` aparece `not_suspended`, com último deploy `dep-dbua2jrrjlhs73a2hjgg` `live` no commit `7c850948...` às **15h48 BRT**. Isso é compatível com preparação V7 em curso, **não prova START nem envio**. Como a instância é paga, o responsável técnico deve confirmar a suspensão após encerrar sua janela de trabalho, preservando operações em progresso; a Trinity **não a suspendeu** nem alterou configuração/custo.

**Risco residual de autorização de áudio — mais concreto, mas não defeito comprovado:** os dez itens `solo_path` do manifesto original mantêm `send_authorized=false` e `manual_listening_complete=false`, embora a fonte operacional documente **aprovação editorial por Lucas** e 11 ativos registrados como READY. `scripts/v7_reviewed_media.py` exige ASR/hash/bytes; `scripts/v7_private_question_sender.py` exige autoridade corrente, linha exata e media ID READY, mas não consulta `send_authorized` (nem sua rota `send()` a consulta). Portanto **READY + campo falso não são uma confirmação de veto técnico implementado**; tampouco são prova de envio indevido, pois há outros fences de runtime. Skynet/NEO devem registrar uma decisão verificável: esse metadado é veto de publicação a ser aplicado ao emissor, ou é informação histórica substituída por **autorização positiva independente e específica ao run**? Conservar os flags até esclarecimento; testar **negação de envio quando falta autoridade real**, sem simular ou disparar mensagens. Não pedir nova aprovação editorial só porque o campo histórico ainda é falso.

**Validação independente desta rodada:** 29/29 inspeções estáticas PASS em fontes GitHub da PR #300: inventário/estados dos dez áudios, hashes, leitura de `send_authorized`, guardas de runtime/linha/READY, ordem do `ready` e lookup antes de `issue_offer_once()`, contenção sem retry automático, pré-condições de mídia no driver, estado do preparo e diferença de filtros do workflow V7. Inspeções **não executam Python nem CI**, não verificam áudio por escuta, não autenticam Meta/Google/PG e não homologam G01–G10. Snapshots: manifesto `dd27bbff`, loader `22c90a7d`, sender `ef20a8ba`, flow `ee5f373c`, driver `2e46fe2f`, workflow `db898028` (SHAs integrais disponíveis nos blobs GitHub). O desalinhamento de `pull_request.paths` para `scripts/v6_intake_sequence.py` já foi apontado pelo Analista [A579](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/300#issuecomment-6957577104); a correção é da equipe técnica e **não bloqueia artificialmente o reteste**.

**Próximo elo Trinity:** após uma execução V7 autorizada, confrontar de forma independente a ordem **apresentação → motivo → visita → exames → tipo condicional → disponibilidade → seleção → confirmação → um booking/Google → recibo**, timestamps e recibos na mesma run; distinguir áudio entregue de áudio ouvido. Enquanto não houver esses recibos, **V6 solo técnico reportado ≠ V7 UX aceito ≠ G01–G10 homologados**. Reter o status formal da matriz #47 sem promover gates.

**Corte documental:** 17/11/2026, ~15h BRT. **Escopo:** QA e aceite, sem integração, deploy ou autorização de envio. Evidências consultadas: [#285](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/285#issuecomment-6955401206), [#299](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/299), [PR #300](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/300) e [matriz #47](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47).

## P0 e separação de responsabilidades

O **run04 V6 concluiu tecnicamente** dois cliques, um booking de teste e readback Google segundo recibos do executor [#285/6955030647](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/285#issuecomment-6955030647). Mas Lucas **rejeitou o atendimento conversacional**: oferta antes da apresentação e antes das perguntas [#285/6955401206](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/285#issuecomment-6955401206). **Não usar sucesso técnico V6 como aceite de UX V7.** V7 está em draft/sem execução real comprovada no corte consultado.

Skynet/NEO são donos do driver, Meta, banco, Google e política de envio; Morpheus mantém suas tarefas. Trinity apenas registra critérios de evidência e aponta incompatibilidades, **não adiciona gate prévio artificial ao ensaio solo autorizado**, não aciona provedores e não edita os arquivos técnicos dos outros donos.

## Achado de revisão — separar elegibilidade, escuta e autorização

No snapshot da branch `work/v7-conversational-test-20261117` (PR #300), `docs/V7_AUDIO_EDITED_RELEASE.json` (blob `dd27bbff4f70a067c14edddef61e9f5c261e75b8`) registra **10 ativos para o caminho solo** e 1 ativo de remarcação fora dele.

**Todos os 10 áudios solo** possuem `transcription_review_complete=true` e `eligible_for_solo_after_runtime_checks=true`, mas também `manual_listening_complete=false` e `send_authorized=false`. Isso comprova uma conciliação por **ASR/transcrição automática**, não escuta humana, autorização de envio ou recepção/reprodução no aparelho.

Código efetivamente lido:
- `scripts/v7_reviewed_media.py` (blob `22c90a7d0dd8d9f78ddc2a478aa99c821500e794`) valida pin de hash, bytes, conjunto de etapas e `transcription_review_complete`, mas **não consulta** `send_authorized` nem `manual_listening_complete`.
- `scripts/v7_private_question_sender.py` (blob do snapshot conferido via conector) chama esse carregador. `media_permitted` verifica **autoridade corrente do runtime + upload READY**, mas **não consulta** `send_authorized` da release. Esses são controles reais e devem ser preservados; o achado **não demonstra envio efetivo nem contorno de autoridade**.

**Risco concreto de QA:** a etiqueta `send_authorized=false` pode parecer bloqueio técnico quando, pelo caminho inspecionado, é apenas metadado; após upload READY e autoridade válida o emissor não a verifica diretamente. Solicita-se à Skynet/NEO que esclareça explicitamente no PR #300 a fonte de autorização positiva e, se o campo for concebido como fence, faça o enforcement correspondente **na própria frente técnica**, com teste negativo. Não trocar `false` por `true` como atalho, não forçar escuta fictícia, nem habilitar upload/envio por esta nota.

**Pontos perceptíveis que precisam de aceite no aparelho:**
- Apresentação original ASR fala «Nexo Saúde» / «Ania» (grafia da voz incerta) enquanto o roteiro proposto mostra «NIA»; conferir escuta e nome pronunciado antes de aceitar a identidade.
- `exam_kind` foi recortado da gravação 04 e transcrito como «me diga qual.»; confirmar se o recorte fica natural após «Você tem algum exame?» e não contradiz os botões de resposta.
- A versão editada de `slot_choice` suprimiu convite por voz e a de `summary_confirmation` não promete correção implementada, mas **ASR não prova o que chegou ou foi reproduzido no WhatsApp**.

## Contrato observável do próximo reteste solo V7 (não é novo bloqueio para implementação)

| Ordem | O que o usuário deverá observar | Evidência mínima, somente se já existir |
|---|---|---|
| 1 | `Oi` voluntário; apresentação com imagem, texto e áudio coerente **antes** das perguntas | timestamps e vínculo linha/destinatário/run; diferenciar API-accepted, delivered e ouvido |
| 2 | Motivo (avaliação/limpeza/revisão) — **aguarda** escolha | revisão da pergunta, opção recebida e commit de resposta |
| 3 | Primeira consulta ou retorno — **aguarda** escolha | correlação ao prompt da etapa 3, não reutilizar resposta antiga |
| 4 | Exames sim/não/não sei — **aguarda** escolha | se sim, pergunta separada sobre tipo; senão pula diretamente ao lookup |
| 5 | Busca de disponibilidade **só depois** do briefing completo | readback Google de BUSY e exclusão do evento V6 preservado de 18/11 às 10h BRT |
| 6 | Oferta com horário real → primeira seleção → resumo do briefing → segunda confirmação explícita | mesma oferta/slot; oferta válida por 300 s, revalidação antes de criar |
| 7 | Exatamente um booking/evento, leitura Google e recibo final; só depois áudio de confirmação e encerramento | evidências idempotentes do mesmo run, estado STOP/cleanup no final |

**Não promover G01–G10 a PASS por testes puros, hashes, entrega Meta ou quantidade de áudios.** M0 solo técnico V6, aceitação conversacional V7 e homologação integral #47 são três afirmações distintas. A matriz integral permanece sem dez gates aprovados formalmente no corte consultado. Remarcação/cancelamento e família são etapas futuras, não escopo deste reteste.

## Reprodução estática da auditoria (sem segredos e sem provedores)

Foram executadas **14/14 asserções de fonte sobre blobs consultados via GitHub**: 10 ativos solo; 10/10 com ASR revisado, sem escuta manual e sem `send_authorized`; 10/10 marcados condicionalmente elegíveis; checagens de leitura de release e ausência dos campos de autorização manual no carregador e no sender; preservação de autoridade/READY; oferta após `ready`; documento reconhece escuta pendente. Todos os predicados retornaram `true`. **Asserções estáticas ≠ testes da suíte Python/CI ≠ prova E2E.** Nenhum arquivo de áudio foi reproduzido ou modificado por Trinity.

**Próximo passo Trinity:** avaliar novos recibos sanitizados e sequência real de mensagens do eventual reteste V7, sem START/SEND/CREATE; solicitar revisão pelo Engenheiro, mantendo a correção de eventual fence na branch da Skynet/NEO. Não houve deploy, merge, credencial, mensagem, despesa ou escrita em banco nesta auditoria.
