# Conciliação dos 30 áudios com a V7

Conciliação documental completa; escuta/transcrição e integração ainda pendentes. Não afirmar 30 áudios conciliados por voz: todos os 30 constam como não revisados por escuta no catálogo. Nenhum envio habilitado por este documento.

## Sequência principal

Imagem de apresentação → áudio 01 (após conferir fala) → pergunta de motivo/02 ajustado → primeira ou retorno/03 → exames/04 ajustado → tipo de exame apenas se sim (gravação específica ausente) → busca/05 → opções/06 ajustado → resumo e confirmação/07 ajustado → evento verificado/09 ajustado → encerramento/30.

Não disparar a sequência inteira: cada pergunta aguarda resposta válida, texto e áudio devem pedir a mesma coisa, e a próxima etapa aguarda o par anterior e a resposta. Áudio+texto depende de preferência/autorização vigente; somente texto não recebe áudio. Sem promessa de canais, aprovação ou serviços não implementados.

## Matriz completa

| Nº | Áudio | Etapa | Conciliação / ajuste |
|---|---|---|---|
| 01 | Boas-vindas | welcome | Roteiro esperado ausente (null); entrega V6 comprovada não comprova conteúdo. Escuta/transcrição necessária. |
| 02 | Motivo da consulta | motive | Convida resposta por áudio e motivo livre; V7 atual aceita somente escolhas fixas. Ajustar gravação/texto ou implementar entrada por voz antes de uso. |
| 03 | Primeira consulta ou retorno | visit | Correspondência semântica com primeira/retorno; texto deve exibir opções 1/2. Pendente escuta e integração. |
| 04 | Exames para a consulta | exams | Já pede informar qual exame, mas V7 separa sim/não/não sei e tipo na etapa seguinte. Alinhar as duas etapas; não repetir este áudio como se fosse pergunta específica de tipo. |
| 05 | Busca de horários | availability_lookup | Somente após briefing completo; exige consulta real de disponibilidade em andamento. |
| 06 | Escolha do horário | slot_choice | Convida texto/áudio, enquanto seleção V6 é exclusivamente botão assinado; ajustar gravação ou implementar canais equivalentes. |
| 07 | Conferência dos dados | summary_confirmation | Convida Sim/texto/áudio e correção; confirmação V6 é botão vinculado. Requer resumo completo e fluxo de correção antes de usar. |
| 08 | Aguardando aprovação do profissional | professional_pending | Depende de aprovação profissional pendente real; fluxo V6 não implementa essa espera. Fora do caminho solo atual. |
| 09 | Agendamento confirmado | booking_confirmed | Exige aprovação profissional, booking e Calendar verificados. Menciona remarcar/cancelar, ainda não comprovados no solo; alinhar capacidades antes de envio. |
| 10 | Pedido de remarcação | reschedule_request | Remarcação fora do reteste inicial; só com booking ativo e fluxo implementado. |
| 11 | Confirmação da mudança | reschedule_confirmation | Convida confirmação por voz/texto; remarcação e canais de confirmação não integrados. |
| 12 | Remarcação concluída | reschedule_done | Somente após remarcação verificada e liberação do horário anterior; não implementado/comprovado na V7. |
| 13 | Confirmação de cancelamento | cancel_confirmation | Convida confirmação por voz/texto; cancelamento não integrado ao reteste inicial. |
| 14 | Cancelamento concluído | cancel_done | Somente após cancelamento efetivo e verificado; nunca junto do pedido de cancelamento. |
| 15 | Horário indisponível | slot_conflict | Somente conflito específico comprovado; não usar em timeout de API. |
| 16 | Pedido de esclarecimento | clarification | Adequado para resposta não compreendida; manter pergunta atual, sem avançar. |
| 17 | Atendimento humano solicitado | human_handoff | Afirma encaminhamento já feito; não usar sem encaminhamento durável real. |
| 18 | Pausa nas mensagens automáticas | stop_ack | Exige pausa persistida e política de última resposta; não enviar após STOP por padrão. |
| 19 | Agendamento pendente | booking_uncertain | Promete aviso futuro; exige acompanhamento real/reconciliação. Não substituir resultado incerto por confirmação. |
| 20 | Sem horários disponíveis | no_slots | Somente consulta bem-sucedida sem vagas, nunca falha/timeout. |
| 21 | Convite para a lista de espera | waitlist_offer | Exige lista de espera operante; não incluir no caminho inicial sem backend. |
| 22 | Inclusão na lista de espera | waitlist_joined | Exige aceite e inclusão durável; não basta resposta do paciente. |
| 23 | Nova opção de horário | waitlist_vacancy | Exige vaga nova real, prioridade e oferta vigente; fluxo fora do reteste inicial. |
| 24 | Lembrete da consulta | reminder | Exige agendamento ativo, horário/local corretos e lembrete devido; não enviar imediatamente ao agendar. |
| 25 | Prazo da oferta expirado | offer_expired | Somente oferta expirada sem booking nem escrita incerta; voltar à disponibilidade. |
| 26 | Horário não aprovado pelo profissional | professional_refusal | Somente recusa explícita real do profissional; não inferir de falta de resposta. |
| 27 | Preferência por texto | text_only | Referência de texto: NÃO enviar áudio para confirmar preferência por somente texto. |
| 28 | Modo áudio e texto | audio_opt_in | Somente após preferência explícita áudio+texto persistida; não autoriza enviar todos os clipes. |
| 29 | Correção de informações | correction | Exige fluxo de correção que invalide resumo antigo e peça nova confirmação; não integrado. |
| 30 | Encerramento do atendimento | conversation_end | Somente encerramento verdadeiro, sem pendência de confirmação ou provider incerto. |

## Lacunas impeditivas de afirmar prontidão

- 01 sem roteiro esperado: conferir a fala original.
- 02, 06, 07, 11 e 13 convidam resposta por áudio sem entrada de voz implementada; 02 também conflita com motivo fixo.
- 04 reúne presença/tipo de exame, enquanto V7 os separa; falta áudio específico para a pergunta condicional de tipo.
- 08/09/26 dependem de estado de aprovação profissional que não pode ser inventado.
- 09/24 mencionam remarcação/cancelamento; verificar essas capacidades ou ajustar gravação.
- 17/19/21–24 prometem encaminhamento/acompanhamento/lista/lembrete: exigir fatos reais antes do envio.
- 27 nunca é enviado como áudio; 18 exige regra explícita de resposta final ao STOP.

## Validação realizada

30/30 identificadores únicos mapeados; etapas/roteiro esperado/hashes e pré-condições preservados no JSON acompanhante. Correspondência semântica inspecionada com as perguntas V5. Isso não é transcrição, teste de reprodução, integração ou entrega WhatsApp. Catálogo original pinado não foi alterado. A revisão da fala precisa ocorrer antes da liberação de cada clipe.
