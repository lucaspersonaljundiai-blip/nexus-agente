# V7 — roteiro do reteste solo aprovado

Lucas aprovou recuperar o atendimento passo a passo da V5: apresentação e áudio antes da oferta; uma pergunta por vez; texto e áudio com o mesmo sentido; reteste completo apenas com ele antes dos cenários adicionais. Esta é a especificação da experiência, não uma declaração de implantação ou revisão por escuta.

## Mensagens e falas correspondentes

Os textos abaixo são roteiros novos propostos para alinhar capacidades, NÃO transcrições dos MP3 existentes. A gravação só pode ser reutilizada depois de comparar sua fala real. Sem entrada por voz implementada, nenhum texto/áudio deve convidar resposta falada. Os dados são fictícios neste piloto.

| Etapa | Texto exibido / fala correspondente | Resposta esperada | Áudio |
|---|---|---|---|
| Apresentação | Olá! Eu sou a NIA, assistente virtual. Vamos fazer um agendamento de teste, com informações fictícias. Vou te fazer uma pergunta por vez. | Não consumir o Oi como resposta ao motivo. Enviar imagem e apresentação antes da primeira pergunta. | 01: conferir fala original; substituir se incompatível. |
| Motivo | Qual é o motivo da consulta de teste? Escolha: 1. Avaliação; 2. Limpeza; 3. Revisão. | Uma das três opções da pergunta atual. | 02: substituir convite a áudio/resposta livre por esta fala. |
| Tipo | É sua primeira consulta ou um retorno? Escolha: 1. Primeira consulta; 2. Retorno. | 1 ou 2, vinculados a esta pergunta. | 03: conferir fala; pode manter se coerente, opções no texto. |
| Exames | Você tem algum exame para apresentar? Escolha: 1. Sim; 2. Não; 3. Não sei. | 1, 2 ou 3. | 04: ajustar para não pedir qual exame nesta etapa. |
| Qual exame — só se Sim | Qual exame você vai apresentar? Escolha: 1. Radiografia; 2. Tomografia; 3. Outro. | Uma das três opções; depois consultar disponibilidade. | Gravação específica ausente: preparar esta fala; não repetir 04 como se fosse esta pergunta. |
| Busca | Obrigada pelas informações. Vou consultar os horários disponíveis para você escolher. | Aguardar consulta real; nenhuma escolha exigida aqui. | 05: conferir fala e compatibilidade. |
| Horários | Escolha um dos horários disponíveis nos botões da mensagem. Depois, vou pedir sua confirmação. Nada foi agendado ainda. | Seleção de uma opção real, vigente e vinculada à oferta. | 06: substituir convite a texto/voz por botões. Datas/horários dinâmicos apenas no texto/botões. |
| Resumo | Confira na mensagem o motivo, o tipo de consulta, os exames, a data e o horário escolhidos. Se estiver tudo certo, toque em Confirmar horário. Ainda não foi agendado. | Segunda decisão explícita; botão vinculado ao mesmo horário/oferta. | 07: alinhar aos botões e ao resumo efetivamente mostrado; não prometer canal de correção antes de implementá-lo. |
| Confirmação final | Seu agendamento de teste foi confirmado. Confira a data e o horário na mensagem. | Somente após booking confirmado e leitura do evento Google correto. | 09: substituir por fala sem promessas de remarcar/cancelar nem aprovação humana não comprovada. |
| Encerramento | Obrigada por participar do teste! | Somente após confirmação final e ausência de pendência. | 30: conferir fala; enviar no encerramento, nunca entre perguntas. |

## Preferência de áudio

Usar a autorização vigente do teste solo para áudio+texto, vinculada à execução; não presumir preferência universal de pacientes. Se houver opção por somente texto, suprimir áudio imediatamente e confirmar por texto. 28 só após aceite áudio+texto persistido; 27 é referência escrita, não um áudio a enviar. Imagem não substitui a primeira pergunta.

## Ordem e recuperação

- Persistir cada pergunta e sua revisão, resultado de saída e resposta correlacionada. Não avançar por mero envio ou timer.
- Texto/botão e áudio da mesma etapa devem estar coerentes. Só liberar etapa seguinte após conclusão conhecida dos envios da etapa e resposta válida. Não tratar aceitação da Meta como prova de ordem no aparelho: conferir a transcrição real do teste.
- Interação rápida pode chegar durante o envio do áudio: persistir/serializar e não descartá-la nem fazer a próxima pergunta ultrapassar o áudio anterior. Resposta a pergunta antiga não responde à nova.
- Se falhar áudio, bloquear avanço automático até resolver ou passar explicitamente a somente texto; não reenviar resultado incerto.
- Invalidar somente oferta anterior quando houver nova consulta; não alterar evento V6 existente. TTL começa quando a oferta é publicada, não durante questionário.
- Expiração/conflito volta a opções novas com novo consentimento; sem trocar horário silenciosamente.

## Não incluir neste primeiro caminho

Não inserir 08/26 sem aprovação/recusa profissional reais. Não anunciar remarcação/cancelamento/lista de espera/lembrete/encaminhamento como concluídos sem respectivas operações. Esses áudios são conciliados na matriz geral, mas pertencem aos próximos cenários. Nenhuma promessa de voz recebida/transcrita.

## Condições ainda pendentes para testar

Conferência por escuta das falas reais; novas gravações/ajustes indicados; armazenamento persistente e recebimento das respostas; transporte sequencial de texto+áudio; integração do briefing ao resumo; publicação da versão integrada e verificação do novo horário livre. Os 9 testes puros anteriores não comprovam essas condições. A V7 não deve ser apresentada como pronta antes disso.
