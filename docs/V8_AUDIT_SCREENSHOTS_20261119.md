# Auditoria da V8 após os prints de Lucas — 19/11/2026

## Conclusão

A V8 publicada ainda não cumpre o conjunto de melhorias solicitado. A rodada
comprovou áudio antes da imagem, coleta das respostas por texto e confirmações
de cada escolha. Não comprovou horários, resumo final, aceite médico, reserva
na Agenda, confirmação final nem briefing automático.

Há diferenças reais de implementação, além da interrupção pelo prazo. Repetir
a mesma rodada sem corrigir essas diferenças não comprova a entrega da V8.

## Escopo e evidências

- Baseline publicado: b547111a4c66cf3464c1a36d64350ae68b4c7efe.
- Rodada: nia-v6-v7-v8-20261119123938.
- Cinco prints enviados por Lucas em 19/11 mostram:
  áudio de 17 segundos antes da imagem às 10h04; escolha Por texto; Avaliação;
  Primeira consulta; Sim para exames; Radiografia; confirmação de cada escolha.
- O último print confirma RECEBIMENTO da mensagem manual das 10h12:
  “Oi, Lucas! Aqui é a NIA. Esta é a mensagem que você pediu pelo chat.”
- Esta é confirmação visual do usuário, não um recibo DELIVERED inventado
  no banco. A mensagem manual é independente da sequência de agendamento.
- READ anterior às 10h06min28s: conversa ready/text, revisão 21,
  greeting real presente, 11 saídas ACCEPTED, áudio inicial DELIVERED,
  zero reservas, run CLOSED, relay=false, política 74, CREATE=false,
  refresh=false.
- O conteúdo clínico é do teste fictício de Lucas; não foram copiados dados
  de pacientes reais nem anexadas as imagens a um serviço novo.

A análise comparou o código publicado, os requisitos recuperados das conversas
de 17–18/11 e os prints. Promessas anteriores do assistente não foram tomadas
como evidência de que uma função está operacional.

## O que funcionou nesta rodada

1. O WhatsApp recebeu o áudio de abertura antes da imagem.
2. A preferência Por texto foi respeitada pelo código atual.
3. Motivo, tipo de consulta, presença e tipo de exame foram coletados.
4. Cada resposta passou por Confirmar/Corrigir e a última escolha foi preservada.
5. A mensagem direta solicitada pelo usuário foi aceita pelo provedor e o print
   posterior comprovou seu recebimento.

A presença de um áudio no print não permite avaliar seu timbre ou qualidade.
A auditoria da fonte identificou qual caminho de síntese é usado.

## Diferenças e funções ainda não demonstradas

| Pedido | Implementação publicada / resultado | Pendência |
|---|---|---|
| Gravação e timbre aprovados na abertura | A rota V8 cria WELCOME_V8_AUDIO com texto; _synthetic_audio escolhe eSpeak pt-br+f3. A gravação fixa existe no manifesto, mas essa rota não a usa. | Restaurar a gravação exata aprovada e conferir os bytes/volume; não substituir silenciosamente por outra voz. |
| Áudio aprovado “Não entendi o áudio” | Falha de reconhecimento produz VOICE_RETRY por síntese. O catálogo solo de dez etapas não inclui a gravação de incompreensão. | Ligar o arquivo aprovado ao caso correto. Falha de reconhecimento e falha de entrega são situações distintas. |
| Atendimento por voz sem clicar até o fim | Modo, perguntas e revisões aceitam voz. Depois de ready, não há voice_prompt para horário/confirmar horário. O ingresso de agendamento aceita somente interactive. | Concluir seleção e confirmação por voz mantendo o vínculo à oferta e ao horário exatos. |
| Dia → horário em etapas separadas | Existe uma única lista com horários agrupados em seções por data; a primeira seleção já é um slot. | Implementar a escolha de dia anterior à escolha do horário. |
| Mais de um dia/horário | Runtime suporta vários candidatos; esta rodada preparou três horários consecutivos do mesmo dia. Nenhuma oferta foi enviada. | Preparar candidatos em datas distintas e verificar disponibilidade real; não confundir lista preparada com oferta entregue. |
| Resumo final com motivo, tipo, exames, data/hora | slot_review monta esses campos, por texto e, se áudio ativo, por voz. | Não alcançado nem entregue nesta rodada. |
| Aviso de pendência no começo e no resumo | A abertura contém o aviso. O resumo anterior ao botão não; approval_pending vem depois da confirmação do paciente. | Alinhar a posição do aviso ao pedido, sem repeti-lo a cada pergunta. |
| Aceite do médico antes da reserva | O bloqueio existe e vincula o aceite à oferta, escolha e confirmação exatas. A interação implementada é a revisão/aprovação privada. | Não houve prova nesta rodada; o pedido automático de aceite no WhatsApp do médico não está ligado a essa composição. O piloto atual continua limitado a Lucas. |
| Google Agenda e confirmação por áudio + texto | Há código de criação/readback e recibo após aceite. No modo voz, áudio final precede texto; no modo texto, o áudio final é suprimido. | Zero reservas nesta rodada. Falta a prova real. A regra de áudio final no modo texto precisa ficar explícita; a ausência de áudio após escolher Por texto não é, isoladamente, prova de falha. |
| Briefing de três campos dez minutos antes | Ausente do fluxo publicado. O complemento separado tem fila e vínculos, mas não é chamado pelo fluxo/receptor/executor. | Integrar envio ao profissional, executor e recibos. Prévia manual não comprova briefing agendado. |
| Continuidade sem repetir respostas | As respostas ficaram persistidas; não existe comando original resume nem transferência para nova rodada. | Acrescentar continuação com procedência, sem reabrir run encerrado ou fabricar novos eventos. |
| Prazo útil e encerramento compreensível | O relógio começa antes do oi; o encerramento fecha banco/log sem aviso WhatsApp. | Corrigir o começo da janela útil e informar interrupção/continuação ao usuário. |

### Distinção de modos

O print mostra escolha explícita Por texto. O código transforma isso em
audio_enabled=false, portanto as revisões escritas vistas no print são esperadas.

As conversas recuperadas exigem confirmação verbal de escolhas e confirmação
final por áudio/texto, mas não esclarecem de forma inequívoca uma exceção ou
obrigatoriedade desses áudios no modo texto. Esta auditoria não altera essa
decisão de produto por suposição. O modo voz inteiro e o áudio final precisam
ser validados com a regra apresentada claramente ao usuário.

### Briefing e aceite médico

A função antiga briefing() fornece um resumo à revisão privada. Ela não envia
automaticamente o briefing de T−10.

O complemento scripts/v8_solo_briefing.py, na branch de estabilização, contém
Motivo, Tipo e Exames, associa a última escolha confirmada à aprovação,
reserva, evento e recibo, separa PREVIEW de SCHEDULED e marca NOT_SCHEDULED
quando não há executor cobrindo a janela. Ainda não está ligado ao fluxo,
ao receptor de status nem a um envio operacional ao profissional.

Nenhum aceite médico foi simulado e a coleta de respostas não vale como aceite
do profissional.

## Prazo: por que a rodada não tinha tempo útil para agendar

Todos os horários abaixo são de Brasília, em 19/11/2026.

| Marco | Horário |
|---|---:|
| Abertura técnica da rodada | 09:46:50 |
| Último instante possível para iniciar oferta | 10:00:50 |
| Áudio e imagem mostrados nos prints | 10:04 |
| Corte operacional dos últimos trinta segundos | 10:06:20 |
| Leitura que encontrou CLOSED | 10:06:28 |
| Prazo nominal configurado | 10:06:50 |

O launcher inicia a contagem de vinte minutos no instante de sua execução,
antes de receber o oi; a espera pela mensagem consome essa janela. O parser aceita somente 5–20 minutos. A oferta precisa de seis minutos
restantes: cinco de validade e um de margem.

Às 10h04, mesmo um questionário já concluído não conseguiria iniciar a oferta.
Uma reprodução local da função original _tick_once(), com estado ready e os
horários simulados de 10h04 e 10h06, retornou V8_OFFER_WINDOW_TOO_SHORT nos
dois casos, sem chamadas externas.

O log real NÃO mostrou essa categoria específica; mostrou
V7_PRIVATE_DRIVER_HELD_NO_RETRY seguido de V7_RUN_CLOSED_CREATE_DISABLED.
Também não houve lookup_text entre as saídas. O encerramento às 10h06min28s
é compatível com o guard das 10h06min20s, mas o log genérico não identifica
inequivocamente a exceção final. Não atribuir essa exceção a uma categoria
que não foi observada.

Trocar apenas o launcher para 24 horas seria recusado pelo parser e não é uma
correção válida. Reabrir CLOSED ou alterar datas diretamente no banco também
não preservaria o contrato atual.

## Continuação correta a preparar

O baseline não possui resume. Uma continuação legítima precisa criar uma nova
rodada vinculada à revisão/hash do questionário concluído, preservando a
mesma clínica, remetente e agenda, e mantendo intacto o registro antigo.

A transferência deve ser única e aceitar apenas uma origem encerrada, com
questionário confirmado, sem operação incerta nem reserva. Ela preserva
respostas e modo, mas não copia greeting, oferta, aceite médico ou recibo como
eventos novos. A disponibilidade, a oferta e o aceite médico devem ser atuais.

Testes necessários: repetição e concorrência da transferência, vínculo
estrangeiro, origem incompleta/incerta, expiração entre leitura e gravação,
preservação da última resposta confirmada e impossibilidade de reservar sem
nova seleção e aceite médico.

## Ordem das correções

1. Corrigir o prazo útil e a continuidade; evitar novo questionário sem tempo
   para chegar à oferta.
2. Recuperar a gravação de abertura e o fallback aprovados, preservando áudio
   antes de imagem/texto.
3. Completar DIA → HORÁRIO e a jornada por voz até a confirmação.
4. Validar resumo, aceite médico, Google e confirmação final na mesma reserva.
5. Integrar prévia e briefing agendado ao executor existente e conferir entrega.

Reaproveitar a base publicada. Não reconstruir o projeto, não contratar serviço
novo, não abrir firewall e não enviar a contatos externos ao teste de Lucas.

## Verificação e limites desta auditoria

- Três leituras independentes da fonte cobriram áudio/voz, agendamento/briefing
  e prazo/continuidade.
- Dez testes locais existentes de conversa e reconhecimento/validação de mídia
  passaram; não são prova de áudio natural, fala real ou entrega WhatsApp.
- A reprodução local do limite da oferta confirmou o bloqueio às 10h04/10h06.
- Não foram refeitos os oito testes PostgreSQL do complemento de briefing;
  continuam sem execução real comprovada.
- Nenhum código de aplicação, serviço, configuração ou mensagem foi alterado
  nesta auditoria. Apenas este registro e o checkpoint de continuidade foram
  atualizados. Não declarar as correções como aplicadas.

## Fontes no código

Baseline publicado b547111a4c66cf3464c1a36d64350ae68b4c7efe:

- scripts/v7_conversation.py: abertura, modos, revisões e voice_prompt.
- scripts/v7_private_question_sender.py: seleção de gravação/síntese.
- scripts/v8_review_audio.py: síntese eSpeak pt-br+f3.
- scripts/v7_reviewed_media.py e docs/V7_AUDIO_EDITED_RELEASE.json: catálogo.
- scripts/v7_private_flow.py: disponibilidade, seis minutos, resumo e confirmação.
- scripts/v6_private_pilot_config.py: máximo de vinte minutos.
- scripts/v6_private_pilot_runtime.py: validade de oferta e margem.
- scripts/v7_pg_conversation.py: guard e persistência.
- scripts/v6_reused_menus.py: lista agrupada por datas.
- scripts/v6_whatsapp_choice_intake.py: ingresso interactive.
- scripts/v7_private_driver.py: comandos, revisão privada e fechamento.
- scripts/v8_solo_medical_approval.py: vínculo do aceite.

Complemento não publicado: scripts/v8_solo_briefing.py na branch
work/v8-stabilization-20261119.
