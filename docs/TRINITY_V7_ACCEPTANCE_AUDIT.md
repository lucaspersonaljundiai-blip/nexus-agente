# Trinity — auditoria independente da experiência e elegibilidade dos áudios V7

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
