# V7 — preparação e evidências (17/11/2026)

Lucas confirmou o uso das versões corrigidas dos áudios na conversa de voz.
Não falta nova confirmação editorial. Isso não comprova implantação nem reteste.

## Concluído no código

- Apresentação antes das perguntas e da oferta; uma pergunta por vez.
- Botões HMAC vinculados ao run, destinatário e revisão da pergunta. Texto numérico também é aceito quando responde à mensagem exata.
- Estado, resposta e próxima saída gravados na mesma transação PostgreSQL. Respostas rápidas aguardam o resultado do áudio correspondente.
- Inbox com replay autenticado; outbox de tentativa única. Timeout, crash ou commit incerto bloqueiam reenvio automático.
- Receptor WSGI confirma à Meta somente após commit; botões do agendamento só chegam ao receptor V6 após completar o questionário.
- Composição privada adia a disponibilidade e o início do TTL até terminar as perguntas. Mantém os dois cliques e o executor de booking/readback da V6.
- Resumo da consulta inclui o briefing persistido antes da confirmação. Áudios de oferta/resumo/recibo/encerramento têm fases próprias e dependem do texto correspondente.

## Áudios

Os 30 MP3 originais foram recuperados do arquivo pinado e transcritos automaticamente com faster-whisper small, revisão do modelo `536b0662742c02347bc0e980a01041f333bce120`. Os hashes de cada MP3 foram conferidos. Não houve escuta humana.

Evidência completa: [transcrições](V7_AUDIO_TRANSCRIPTS.json).

Foram preparados 11 arquivos a partir da voz original: 10 etapas do caminho solo e uma correção de remarcação, que permanece fora desse reteste. Os cortes removem convites a entrada por voz não suportada, separam presença/tipo de exame e removem promessas incompatíveis. A pergunta condicional usa o trecho “me diga qual”, com as opções de exame no texto/botões.

A transcrição do áudio 12 indica um trecho adicional de orientação interna sobre confirmação no banco/agenda. A versão editada o remove; o original não deve ser enviado como correção. No áudio 30, a frase inicial difere do roteiro escrito. A grafia de nomes próprios na transcrição automática não é prova da pronúncia.

Os arquivos editados foram transcritos novamente e comparados semanticamente com suas etapas. Proveniência, intervalos de corte, hashes e transcrições estão no [manifesto editado](V7_AUDIO_EDITED_RELEASE.json). O carregador aceita apenas o hash exato desse manifesto e dos arquivos correspondentes. Isso não autoriza envio sem run/consentimento/registro de upload válidos.

## Validação atual

Commit `f3481315dd7894280cb30c6290b7d38b7f10c06c`: [V7 em PostgreSQL 16](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/44148318589), 69 testes V7 + 16 runtime V6 + 15 host V6 passaram. [Recibos V6](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/44148318521) e [verificações unitárias independentes](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/44148318738) também passaram. Provedores simulados; não é validação ponta a ponta no WhatsApp.

O executor privado V7 agora tem prepare/run/stop, checagem de todas as mídias antes do START e contenção que inclui o outbox V7. A preparação admite bookings antigos somente CONFIRMED, em runs CLOSED, sem apagá-los. A montagem preserva callback Meta /webhooks/whatsapp/v6 e a página estática /privacidade, mantendo a V7 desligada por padrão. Notificações de entrega assinadas e vinculadas recebem ACK sem movimentar a conversa.

Procedimento: [operação privada V7](V7_OPERACAO_PRIVADA.md).

## Validação anterior

Commit `0fd1f0b197165960318b4ef3da8e2bac11293a15`:

- [V7 + PostgreSQL 16 e regressões do runtime/host V6](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/44143557101): 42 testes V7, 16 de runtime V6 e 15 de host V6 passaram.
- [Recibos V6 + PostgreSQL 18](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/44143557084): passou.
- [Verificações unitárias independentes V6](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/44143557107): passou.

São testes com provedores simulados e bancos descartáveis; não comprovam entrega no WhatsApp nem criação de evento V7. Dois testes adicionais de integridade dos arquivos editados passaram localmente e foram acrescentados para a próxima rodada.

## Operação real — atualização de 17/11/2026

- Migração aditiva aplicada no PostgreSQL privado às aproximadamente 15h15 (Brasília), com as quatro tabelas e permissões mínimas conferidas.
- Lucas concedeu autorização específica para renovar o aplicativo NEXUS V6 Teste Isolado com os escopos anteriores de gerenciamento e mensagens WhatsApp Business. A renovação Meta foi concluída; não há nova aprovação pendente dessa mesma ação.
- Executor privado implantado no commit 7c850948734babb37c304d6c97c89bc4a10f3d65. Deploy dep-dbua10uk1f9s739t9490 LIVE às 15h44 de 17/11. Configuração Meta corrigida por substituição integral, seguida de nova implantação.
- Consulta real V6ExclusiveMetaLine.verify retornou True na nova instância. Conferiu aplicativo, callback e linha exclusivos. Nenhum valor de credencial integra este relatório.
- Upload privado explícito concluído: 10 áudios editados e uma imagem com estado READY. Saída final: V7_APPROVED_ASSETS_READY 11; WHATSAPP_MESSAGES_SENT 0. Isso comprova registro na Meta, não entrega ao aparelho.
- Configuração Google existente localizada em custódia privada para preflight. A validade efetiva da credencial e da política ainda está em conferência.

## Pendente antes do teste

1. Validar credencial/política Google e preparar novo run com horário realmente livre. Preservar o evento V6 de 18/11/2026, 10h–10h30.
2. Implantar e configurar a montagem pública V7, ainda desligada por padrão; preservar callback /webhooks/whatsapp/v6 e /privacidade.
3. Iniciar e concluir o teste solo, verificar entrega e booking/readback; depois conter o run, remover configuração temporária e suspender o executor.

Até esta atualização não houve START V7, mensagem WhatsApp V7 nem evento V7. O terminal está temporariamente ativo para preparação; a suspensão deve ser conferida ao encerrar o trabalho. Código e evidências simuladas continuam distintos da prova ponta a ponta.

## Acessibilidade auditiva no WhatsApp para a próxima versão

- Em cada pergunta, a pessoa deve receber primeiro o áudio com a pergunta e todas as opções de resposta. O texto e os botões correspondentes devem chegar depois.
- Assim que o NEXUS registrar uma resposta, a NIA deve confirmar por áudio a escolha exata antes de fazer a próxima pergunta. A regra vale também para respostas como “Sim”, “Não” e “Não sei”. A fala deve identificar a pergunta quando uma resposta isolada puder gerar dúvida.
- Exemplo do teste de exames. Ao registrar “Sim”, a NIA diz “Você informou que vai apresentar exames”. Em seguida pergunta por áudio “Qual exame você vai apresentar? Radiografia, tomografia ou outro?”. Depois envia o texto e os botões. Ao registrar a escolha, diz “Você escolheu radiografia”.
- Ao selecionar um horário, a pessoa ouve a data, a hora e o pedido de confirmação. A NIA anuncia o agendamento confirmado somente após verificar a reserva na agenda e no banco.
- Critério de aceite no aparelho. Uma pessoa que acompanha o atendimento por áudio consegue identificar a pergunta, conhecer as opções e ouvir qual resposta ficou registrada a cada etapa. Conferir a ordem em que as mensagens chegam no WhatsApp, inclusive quando a pessoa responde rapidamente.

Requisito registrado para a próxima versão. Implementação e validação no WhatsApp pendentes.

## Início da conversa no próximo teste

O paciente inicia a conversa no WhatsApp. Ao abrir a sessão de teste, a NIA aguarda a primeira mensagem do paciente. Uma saudação como “Oi” é um exemplo válido. Só depois de receber essa mensagem a NIA se apresenta e inicia o atendimento.

Critério de aceite: na conversa do teste, a primeira mensagem é do paciente e a apresentação da NIA aparece como resposta. Abrir a sessão, por si só, não dispara imagem, áudio, texto ou pergunta.

## Retorno sobre a escolha de horário na V7

A rodada solo foi configurada com um único horário. A NIA pediu para escolher e ofereceu 18/11/2026 às 10h30. O paciente selecionou o horário e recebeu a confirmação pelo WhatsApp após o segundo clique. Lucas escolheu o único horário para concluir o teste. Essa escolha não representa preferência por esse horário.

### Apresentação dos horários no próximo teste

A NIA deve apresentar um quadro por dia, em ordem de data. Cada quadro começa com a data e reúne, logo abaixo, todos os horários livres daquele dia, em ordem de horário. O dia seguinte recebe seu próprio quadro. O paciente escolhe um horário no quadro da data desejada e depois confirma a combinação de data e hora.

Validar no WhatsApp com pelo menos dois dias que tenham mais de um horário livre. Conferir que cada data aparece no topo do respectivo quadro, que a lista corresponde à disponibilidade daquele dia e que o resumo de confirmação reproduz exatamente a data e o horário escolhidos.

### Narração do resumo de cada agendamento

Para frases fixas, a NIA pode usar os áudios já gravados. Para mensagens cujo conteúdo depende das respostas do paciente ou da disponibilidade da agenda, usar síntese de voz em tempo de atendimento. O primeiro caso obrigatório é o resumo antes da confirmação.

Gerar o texto e a narração do resumo a partir das mesmas respostas registradas e do mesmo horário selecionado. Ler o motivo, o tipo de consulta, as informações de exames que o paciente forneceu e a data e hora escolhidas. Omitir campos que não se aplicam. Falar a data e a hora por extenso e terminar perguntando se o paciente confirma. Enviar primeiro o áudio e depois o resumo escrito com a opção de confirmar. Se o paciente mudar uma escolha, gerar a narração do resumo atualizado.

Na validação, usar dois agendamentos fictícios com escolhas diferentes. Ouvir os áudios no WhatsApp, comparar cada um com o texto e verificar se é possível decidir ouvindo apenas o resumo. A fala de agendamento confirmado só entra depois da confirmação do paciente e da verificação da reserva.

### Retorno por voz e correção de cada resposta

Após cada resposta, inclusive um toque em botão, a NIA deve dizer em voz alta exatamente o que registrou, com o contexto da pergunta, antes de apresentar a próxima. Isso vale desde a primeira escolha, inclusive para respostas sim/não, tipo de exame, data e horário. O resumo final complementa esse retorno.

A pessoa deve ouvir também como corrigir uma escolha feita por engano. Exemplo: “Você escolheu limpeza. Se tocou por engano, diga ‘corrigir’.” Ao pedir correção, a pessoa pode refazer a escolha sem reiniciar o atendimento. A NIA confirma por voz a resposta corrigida e usa essa resposta nas etapas seguintes e no resumo.

Critério de aceite: no WhatsApp, uma pessoa seleciona de propósito a opção errada, identifica o erro só pelo áudio, corrige a escolha e ouve a nova confirmação. Verificar que apenas a escolha corrigida aparece no resumo.

### Escolha entre Modo Voz e Modo Texto

O paciente inicia a conversa. A primeira resposta da NIA oferece a escolha em áudio e depois em texto: “Olá, eu sou a NIA. Você prefere conversar por voz ou por texto? Pode me mandar um áudio dizendo ‘por voz’ ou ‘por texto’.” Aceitar a escolha falada desde essa primeira pergunta. A pessoa escolhe por preferência, sem precisar explicar o motivo.

No Modo Voz, aceitar mensagens de áudio em linguagem natural em todas as etapas. Falar uma pergunta por vez, dizer as opções, repetir com contexto a resposta registrada e aceitar pedidos falados para repetir ou corrigir. Na escolha de horário, ler a data e os horários livres daquele dia e permitir ouvir outro dia, repetir as opções ou escolher um horário falando. Nenhuma etapa exige ler, digitar ou tocar num botão de opção ou de confirmação da NIA.

Antes de reservar, narrar o resumo atualizado e perguntar se a pessoa confirma aquele agendamento. Aceitar uma confirmação verbal inequívoca dada em resposta a esse resumo. Um “sim” anterior, por exemplo sobre levar exames, vale apenas para aquela pergunta. Se o áudio estiver ambíguo ou incompreensível, pedir esclarecimento antes de avançar. Depois de verificar a reserva, comunicar o resultado por voz. Se a pessoa preferir Modo Texto, seguir com as mensagens e opções na tela.

Critério de aceite: uma pessoa inicia por áudio, escolhe o Modo Voz por áudio, corrige uma resposta, escolhe dia e horário e confirma a reserva falando, sem usar os botões de resposta da NIA. Validar também o caminho de texto e que uma resposta ambígua ao resumo não cria reserva. Requisito para a próxima versão, pendente de implementação.
