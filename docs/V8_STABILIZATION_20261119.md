# NEXUS V8 — checkpoint de estabilização, 19/11/2026

> **Atualização mais recente — imagem da NIA (19/11, 20h43 de Brasília):** o código `bfab8468fa2615976a70b9ea175cb40872a02731` está ativo nos dois serviços, com imagem habilitada no worker para novos planos. Os sete recibos anteriores e o agendamento foram preservados. Consulte [o checkpoint da imagem](V8_NIA_IMAGEM_20261119.md) para implantação, testes e evidências. Os checkpoints abaixo mantêm o registro das etapas anteriores.

## Agendamento concluído e refinamentos ativos — 19/11, 19h57 de Brasília

A sessão `v8s-solo-20261119-a` está `BOOKED`, geração 1. O agendamento de teste
para **19/11, das 19h às 19h30 de Brasília** foi verificado às 17h39min39s, após
três ações reais distintas: seleção, confirmação do paciente e aprovação
profissional do teste. A confirmação final foi **entregue** no WhatsApp às
**17h39min42s**, conforme callback assinado para a mesma mensagem.

A auditoria conferiu o claim e ledger `CONFIRMED`, a configuração do booking,
os prompts e tokens das três ações históricas e os 19 envelopes persistidos.
O run e o epoch estão fechados, as leases liberadas e CREATE/refresh desligados.
Uma consulta adicional ao evento não foi feita porque o token já havia vencido;
o resultado documentado é o recibo da verificação real durante a reserva.

O usuário pediu refinamento. Foram corrigidas as consultas **status/situação/meu
horário**, sem conceder continuação ou aprovação, e o aviso de **horário
indisponível**, separado de prazo vencido. Mensagens históricas permanecem
compatíveis. **59 testes focados passaram** e **20 planos canônicos** foram
comparados com a versão anterior.

Código atual: `94b572f6de4212dab66d85556929230009d575c0`. Worker e receiver foram
atualizados nos serviços existentes e estão `live`. A leitura posterior, às
19h56min44s, confirmou a mesma reserva e uma única confirmação final. Os novos
termos foram testados de forma sintética; ainda não havia evento real
`STATUS_QUERY` nessa checagem.

Veja o [checkpoint atualizado, provas e limites](V8_DURABLE_SESSION_20261119.md).
As seções seguintes preservam estados anteriores e não representam o resultado
atual.

## Histórico: sessão durável ativa — 19/11, 16h37 de Brasília

A opção A escolhida foi implementada, validada com 261 testes e implantada nos dois serviços existentes. O código ativo é `ac62debfb329daf59c87612546a436849fa8b7eb`.

O questionário foi adotado uma única vez na sessão `v8s-solo-20261119-a`, com validade original até 20/11 às 10h06min19s de Brasília. Os runs históricos continuam fechados. A consulta real à agenda retornou três opções de teste; o supervisor está ativo em `WAIT_USER_MESSAGE`, sem nova mensagem enviada nem reserva criada nesta sessão.

O próximo passo depende de uma mensagem real “continuar” no WhatsApp do teste. Depois são necessárias escolha e confirmação no papel de paciente e aprovação no papel profissional. O consentimento atual da agenda termina em 19/11 às 21h58min25s; o prazo do questionário não amplia esse acesso.

Veja o [checkpoint e runbook da sessão durável](V8_DURABLE_SESSION_20261119.md), com deploys, migração, adoção, limites e captura da implantação. As seções abaixo preservam o histórico anterior.


## Resultado encerrado, sem reserva — 19/11, 15h34 de Brasília

Leitura real às 18h34min25s UTC, pelo Shell do mesmo worker (instância 9dvt9),
em transação PostgreSQL READ ONLY. Esta seção registra o encerramento histórico dessa rodada.

- Rodada nia-v6-v7-v8-20261119162211: CLOSED, relay=false.
- O processo original PID125 não está mais executando o helper.
  child-result.json: V8_ORIGINAL_DRIVER_RETURNED, exit_code=2,
  automatic_retry=false.
- Log terminal: V8_WAITING_MEDICAL_APPROVAL, depois
  V7_PRIVATE_DRIVER_HELD_NO_RETRY e V7_RUN_CLOSED_CREATE_DISABLED.
  A mensagem genérica de HOLD não determina, sozinha, a exceção interna exata.
- Oferta v8-offer-20261119162211 permanece CONFIRMED no registro histórico;
  expires_at=19/11/2026 13h44min45s Brasília e validade atual=false.
  CONFIRMED significa confirmação do paciente, não agendamento concluído.
- Zero medical_approvals e zero bookings para a rodada.
- Política Google revisão78: CREATE=false, refresh=false.
- Uma proveniência de retomada preservada. Menu SLOT e os quatro textos
  (resume_notice, availability_lookup, slot_review, approval_pending)
  continuam ACCEPTED, sem delivery_state. Nenhum envio foi repetido.
- O horário anteriormente escolhido, 15h00–15h30 de 19/11, já passou na
  verificação. Não pedir aceite tardio nem criar reserva usando essa oferta.

A revisão somente leitura do código publicado confirmou que não há renovação
simples disponível: a origem já transferida é rejeitada por
source_already_transferred e pela unicidade de intake_resumptions; o destino
da retomada é rejeitado como nova origem (source_is_resumption).
issue_once() não oferece renew/reissue, e confirmed_for_receipt() não autoriza
nova reserva. Não reexecutar o iniciador, apagar proveniência, reabrir CLOSED,
estender expires_at antigo ou copiar aceite.

Próxima alternativa técnica, ainda não implementada nem validada nesta etapa:
um ciclo explícito de nova oferta que preserve as respostas, consulte novamente
a disponibilidade, obtenha nova confirmação do paciente e novo aceite do
profissional. Deve preservar o histórico expirado e ser validado antes de
publicação. Isso não exige recriar o módulo DIA→HORÁRIO anteriormente bloqueado.
A outra rota já existente reiniciaria o questionário; ela não foi utilizada.

Esta checagem não iniciou rodada, não aprovou pedido, não enviou WhatsApp e não
fez chamada de criação à agenda. O teste ponta a ponta permanece incompleto.


## Retomada executada; escolha confirmada; aceite profissional pendente — 19/11, 13h42 de Brasília

Estado observado às 16h41min44s UTC e conferido às 16h42min32s UTC.
Esta seção substitui o estado operacional das seções históricas abaixo.

- Rodada nova: nia-v6-v7-v8-20261119162211, oferta v8-offer-20261119162211.
  RUNNING, relay=true. Janela de 13h39min09s até 13h59min09s Brasília.
- Origem nia-v6-v7-v8-20261119123938 transferida uma única vez; proveniência
  persistida. Origem histórica preservada. Destino ready/text, revisão 0,
  audio_enabled=false. Avaliação, primeira consulta, exames sim, radiografia.
- Avisos resume_notice e availability_lookup ACCEPTED; menu SLOT ACCEPTED.
  Houve seleção e confirmação reais recebidas: oferta CONFIRMED, selecionado
  v8-slot-20261119162211-1, em 19/11/2026 às 15h00 Brasília, duração de teste
  30 minutos. slot_review e approval_pending também ACCEPTED.
- Driver no estado V8_WAITING_MEDICAL_APPROVAL. Zero aprovações profissionais
  e zero bookings na leitura. CONFIRMED na oferta representa a confirmação
  do paciente, não um evento criado no Google Calendar.
- Prazo desta oferta e do registro de aceite: 13h44min45s Brasília.
  A janela de atendimento até 13h59min09s não prolonga esse prazo.
  Referência exata de revisão: 052e0be0f3042241bd279065.
  O próximo passo exige aceite profissional explícito para essa seleção.
  Não interpretar “continue” anterior à seleção como esse aceite, nem emitir
  approve automaticamente. Revalidar prazo e estado antes de qualquer ação.
- O processo isolado PID 125 foi observado vivo, com o helper r2 esperado.
  Política Google revisão 77: CREATE=true no escopo e janela do teste,
  refresh=false. O driver original mantém o STOP em finally.
- Não há comprovação de agendamento concluído. ACCEPTED não foi convertido
  em DELIVERED: delivery_state das saídas V7 estava nulo. As interações
  autenticadas de seleção/confirmação demonstram avanço real do usuário.

### Preparação e falha local resolvida

A credencial Google foi renovada uma única vez pelo módulo original:
V6_REFRESH_STORED_VERIFIED_NO_CREATE, seguida de
V6_ACCESS_READY_CREATE_STILL_CLOSED. A linha Meta e os 12 ativos foram
verificados. Nenhum serviço adicional ou abertura de firewall foi necessário.

Somente run_id e offer_ref do vínculo do receptor foram atualizados, com
leitura de confirmação. O receptor recebeu o SHA exato
aaf81d6a85f085b5db6744b052ea10502c828f4b no deploy
dep-dbvi8d0n74is739l2840, LIVE às 16h32min16s UTC (13h32min16s Brasília).
Worker permaneceu no mesmo SHA e deploy dep-dbvg3bbm8hqs739sstl0.

A primeira tentativa local foi recusada antes de Popen/START/transferência/envio:
V8_PRIVATE_ATTEMPT_DIRECTORY_DENIED. A pasta nova herdou SGID (02700) do
servidor. READ confirmou pasta vazia, nenhuma rodada nova e nenhuma proveniência.
Helper e pasta dessa tentativa foram preservados sem reutilização.

A alternativa foi testada em uma pasta de prova nova no mesmo servidor:
normalizar apenas o diretório recém-criado e de propriedade do processo,
por descriptor O_DIRECTORY|O_NOFOLLOW, de 02700 para 0700; arquivo de prova
0600. Resultado V8_PRIVATE_DIRECTORY_NORMALIZATION_VERIFIED.
O helper r2 mantém o guard estrito 0700, cria outra pasta exclusiva, verifica
a tentativa anterior vazia e o banco não consumido antes de iniciar.

Helper r2: ops/private_launchers/v8_resume_20261119162211_r2.py,
SHA-256 ef4807f22e3cb2a1c1a581b864c703974d4394494c805b79658d0896bacca78a.
Executado uma única vez. Não executar novamente: a origem já foi consumida.
Evidências privadas no worker: /tmp/nexus-v8-resume-20261119162211-r2.
Não reabrir run encerrado, não alterar expires_at nem copiar aceite profissional.

Permanecem pendentes DIA→HORÁRIO em etapas, seleção/confirmação por voz,
timbre aprovado nas falas dinâmicas, operação contínua e briefing T−10.
Nenhuma tentativa de contornar o bloqueio anterior do módulo DIA→HORÁRIO.


## Publicação e preparação confirmadas — 19/11, 11h14 de Brasília

Estado histórico anterior à retomada; o estado mais recente está no topo.
A aplicação publicada é o commit aaf81d6a85f085b5db6744b052ea10502c828f4b,
com a abertura gravada, fallback gravado e mecanismo de retomada privada.

- Worker nexus-admin-terminal-temporario: deploy dep-dbvg3bbm8hqs739sstl0,
  LIVE em 19/11 às 14h03min59s UTC (11h03min59s Brasília).
- Receptor nexus-v6-standby-teste: deploy dep-dbvg4h3l550s739m6nog,
  LIVE às 14h06min42s UTC (11h06min42s Brasília).
- Ambos receberam exatamente esse SHA. O vínculo do receptor permaneceu na
  rodada encerrada anterior; não se iniciou um atendimento pela publicação.
- A migration v8_resume.sql foi aplicada uma única vez pelo owner, com COMMIT
  confirmado. Foram verificados SELECT+INSERT somente para o runtime e zero
  linhas na proveniência. Uma conexão real pela validação de runtime publicada
  passou depois da migration.
- O uploader V8 confirmou todos os 12 ativos: imagem e 11 áudios. Onze
  retornaram EXISTING_READY, incluindo a abertura aprovada; o fallback de voz
  retornou READY. Resultado final: V8_APPROVED_ASSETS_READY 12 e
  WHATSAPP_MESSAGES_SENT 0.
- READ posterior confirmou a origem real elegível, revisão 21 e hash canônico
  ae62661d7780591ea2178776614192ce5e4d3bbd33a07ea52fda40a38d8ff2b9 inalterado.
  As duas gravações estavam READY, com os tamanhos e hashes aprovados.
  Permaneciam zero rodadas ativas, zero retomadas, CREATE=false e refresh=false.

Esta etapa não transferiu respostas, não enviou mensagem e não criou evento.
A continuação está preparada, mas ainda não foi executada no WhatsApp. Deve
preservar a escolha Por texto e avançar do questionário concluído para a
consulta de disponibilidade. A confirmação do agendamento continua dependendo
do aceite do profissional.

Antes de iniciar, coordenar a interação imediata com Lucas: a janela atual
continua limitada a 20 minutos desde sua abertura, a oferta dura cinco minutos,
e esta versão consome a origem uma única vez no COMMIT da transferência. Não
iniciar outra espera ociosa nem fabricar interações para concluir o teste.
Preparar uma nova rodada pelo procedimento original, conferir/renovar a
credencial Google pelo módulo original quando necessário, atualizar somente o
novo vínculo de teste e executar a retomada com o descritor exato. A origem
CLOSED permanece preservada; não reutilizar o helper da rodada antiga.

Continuam pendentes DIA→HORÁRIO em etapas, seleção/confirmação de horário por
voz, timbre aprovado nas falas dinâmicas, operação contínua e briefing T−10.
O bloqueio de filtro encontrado na tentativa do módulo DIA→HORÁRIO não foi
contornado. O estado LIVE dos serviços não é prova de agendamento concluído.

## Correções preparadas e comprovadas no banco — 19/11, 11h de Brasília

A abertura aprovada com volume reduzido e a gravação de incompreensão foram
recuperadas com os bytes originais e integradas por manifesto fixado. A abertura
não passa pelo TTS. A transcrição local da gravação confirmou que ela já contém
o aviso de aceite médico; o texto de escolha de modo foi ajustado para não
repetir esse aviso. As revisões dinâmicas ainda usam o timbre anterior.

A retomada privada agora valida origem encerrada, respostas confirmadas,
abertura entregue, destinatário, clínica e agenda, e copia somente as respostas
e o modo para uma nova rodada. Registra proveniência append-only em transação,
sem reabrir a origem ou copiar ofertas, aceite médico, greeting ou recibos.
Commit incerto encerra o driver sem retry automático. A conexão de runtime
reconhece somente o par SELECT+INSERT da nova tabela e rejeita privilégios extras.

O commit d849e9601b641956010cd8147b26832ad4dd26cc foi persistido na branch de
estabilização. Os 23 blobs locais foram comparados ao GitHub, sem divergência.
Uma cópia isolada no worker existente executou 112 testes em 130,921 segundos:
todos PASS, nenhum SKIP, incluindo 40 testes PostgreSQL. O banco v7_disposable
foi criado no servidor existente, vazio e identificado como descartável; não
houve nova instância nem firewall público. Usaram-se conexões distintas com as
credenciais já existentes de owner e runtime, sem mudar membership de roles.
O ajuste posterior que remove o aviso duplicado passou em 21 testes dirigidos.

READ da origem real nia-v6-v7-v8-20261119123938 confirmou elegibilidade,
revisão 21 e hash ae62661d7780591ea2178776614192ce5e4d3bbd33a07ea52fda40a38d8ff2b9.
Não houve transferência real, nova rodada, mensagem ou agendamento nesta etapa.
Nesse ponto, deploy, migration e preparação de mídia ainda estavam pendentes.
Sua execução posterior está comprovada na seção de estado atual acima.

A tentativa do módulo DIA→HORÁRIO/voz recebeu aviso de filtro de conteúdo
sem motivo específico. Não se repetiu a tentativa por outro agente ou rota.
Dia e horário em duas etapas, seleção por voz, timbre dinâmico, operação
contínua e briefing T−10 permanecem pendentes. Não apresentar esta correção
parcial como V8 concluída. Detalhes: docs/V8_AUDIO_RESUME_20261119.md.


## Auditoria após os prints de Lucas — 19/11, após 10h19 de Brasília

Lucas confirmou visualmente o recebimento da mensagem manual das 10h12 e
mostrou o fluxo até a confirmação de Radiografia. Em seguida pediu:
“Tá faltando um monte de coisa aí dá uma olhada”.

A auditoria completa está em docs/V8_AUDIT_SCREENSHOTS_20261119.md.
A abertura e o questionário funcionaram, mas a V8 permanece incompleta:
gravação aprovada substituída por síntese na rota V8; fallback gravado não
integrado; voz sem cliques não cobre horário/confirmação; lista por data não é
DIA→HORÁRIO em etapas; briefing T−10 não está conectado; não há retomada do
questionário concluído em uma nova rodada. Resumo/aceite/Agenda/confirmação
não foram alcançados. A escolha Por texto explica a ausência de áudio nas
perguntas dessa captura, sem comprovar falha do modo voz.

A janela começou às 09h46min50s; o limite de seis minutos para uma oferta
acabou às 10h00min50s, antes do áudio mostrado às 10h04. A reprodução local do
fluxo original com ready às 10h04/10h06 retornou V8_OFFER_WINDOW_TOO_SHORT.
Isso não identifica a exceção genérica do log REAL: o fechamento observado às
10h06min28s é compatível com o guard de 10h06min20s, não prova inequívoca da
causa terminal. Não repetir essa atribuição como certeza.

Preservar respostas/rodada antiga. Não reabrir CLOSED, fabricar greeting,
copiar aceite médico ou tratar a mensagem manual como continuação do agendamento.
Preparar continuação com vínculo persistente à origem e tempo útil de atendimento,
junto das demais correções descritas. Não abrir nova rodada idêntica para afirmar
que as lacunas foram resolvidas.

Esta etapa fez auditoria e registros, sem mudar aplicação, configuração,
serviços ou enviar mensagens. Dez testes locais existentes passaram; os testes
PostgreSQL do complemento continuam sem prova real. Confirmação visual da
mensagem manual não foi convertida artificialmente em recibo Meta no banco.

## Resultado real e mensagem pedida por Lucas — 10h06–10h13 de Brasília

A rodada nia-v6-v7-v8-20261119123938 recebeu uma interação real. Na leitura
das 13h05min38s UTC, greeting_seen=true e a conversa havia avançado até
exams/text, revisão 13. O áudio de abertura estava ACCEPTED e DELIVERED.
A imagem e as perguntas anteriores estavam ACCEPTED. O ATTEMPTED da pergunta
sobre exames foi apenas uma captura em voo: a segunda leitura confirmou
ACCEPTED, sem repetição de envio.

Às 13h06min28s UTC (10h06min28s Brasília), o driver havia encerrado; run CLOSED,
relay=false, política 74, CREATE=false e refresh=false. A conversa concluiu
a coleta em ready/text, revisão 21. As 11 saídas da rodada estavam ACCEPTED:
abertura em áudio, imagem, modo, perguntas e revisões. O áudio de abertura
possuía confirmação DELIVERED; não generalizar esse recibo às demais saídas.
Não houve reserva. O fechamento ocorreu no guard dos últimos 30 segundos da
janela, com V7_PRIVATE_DRIVER_HELD_NO_RETRY seguido de
V7_RUN_CLOSED_CREATE_DISABLED. Não reabrir esse run nem apagar seus registros.

Durante a verificação, Lucas pediu expressamente no chat: “Me manda msg vc”.
Para cumprir esse pedido, foi usada a função ORIGINAL
operator_whatsapp_send.send_once(), separada do piloto V7/V8. Não foi necessário
falsificar greeting, alterar fase, reabrir a rodada ou introduzir código no app.

- Mensagem: “Oi, Lucas! Aqui é a NIA. Esta é a mensagem que você pediu pelo chat.”
- Request ID único: lucas-chat-message-20261119-130303.
- Duas tabelas de operador existentes confirmadas; nenhum DDL ou deploy.
- Destinatário validado pelo config privado do teste e pelo HMAC da conversa,
  clínica/agenda exatas, consentimento vigente e áudio anterior DELIVERED.
- Antes da chamada e no pre_http_check: linha exclusiva verificada por READ,
  janela operacional desta ação limitada até 13h17 UTC, run CLOSED, nenhuma
  rodada ativa, nenhuma saída V7 incerta e CREATE/refresh desabilitados.
- A função persistiu a tentativa no PostgreSQL antes de UM POST e persistiu o
  resultado: state=accepted, provider_accepted=true, external_attempts_this_call=1,
  result_persisted=true, retry_allowed=false, sem erro do provedor.
- delivery_confirmed=false e read_confirmed=false para esta mensagem direta.
  Aceitação do envio não prova entrega. O receiver V7 pode não encaminhar esses
  recibos ao ledger de operador; aguardar confirmação de Lucas ou recibo válido.
- A rota pública de operador permaneceu desabilitada; a chamada privada usou a
  autorização específica do usuário e os guardrails descritos acima.
- Intenção privada guardada em
  /tmp/nexus-v8-20261119123938/operator-chat-130303-intent.json.
  Nunca repetir essa solicitação se o resultado ficar incerto.

Os logs de aplicação do receiver também mostraram TERM às 12h59min34s UTC e
nova instância às 13h03min51s–56s, sem novo deploy; ambas no mesmo baseline.
Os logs HTTP vazios não comprovaram ausência de callback: o banco comprovou
o greeting e o avanço real. A causa do reinício não foi comprovada nesta leitura.

Falta a etapa de horários, aceite médico, reserva e confirmação final.
O complemento de briefing continua separado e não publicado.

## Nova rodada aberta após continuar — prova às 09h47 de Brasília

Lucas pediu para continuar. A rodada anterior permanece encerrada e preservada.
Foi preparada e aberta uma nova rodada solo, somente para Lucas e a agenda
NEXUS — Testes, preservando áudio primeiro e o aceite médico obrigatório.

- READ da inscrição do aplicativo Meta confirmou WhatsApp active=true,
  messages_subscribed=true e callback correspondente ao receptor. Isso confirma
  configuração, sem comprovar recebimento de uma mensagem real.
- Antes da abertura: zero rodadas ativas, leases, reservas pendentes ou saídas
  incertas. O módulo original renovou Google uma vez, com
  V6_REFRESH_STORED_VERIFIED_NO_CREATE; preflight READY e validade até
  13h43min06s UTC (10h43min06s Brasília).
- O binding do receptor recebeu os novos run/offer, preservando clínica,
  remetente e número. Publicação única dep-dbveu1mtlv9c738m18e0, LIVE às
  09h44min34s Brasília, no SHA b547111a4c66cf3464c1a36d64350ae68b4c7efe.
  O worker permaneceu no mesmo deploy e não foi reiniciado.
- Os 11 ativos exatos do manifesto foram conferidos READY; a linha extra
  histórica não foi usada como evidência da disponibilidade dos ativos.
- Helper executado uma única vez; SHA-256
  fff0729e7d1de87c0989535b12cec3f093f9c07c5dbb7a5e9020726b10c7428a.
  Rodada nia-v6-v7-v8-20261119123938, oferta v8-offer-20261119123938,
  artefatos privados em /tmp/nexus-v8-20261119123938.
- Janela: 12h46min50s–13h06min50s UTC, isto é,
  09h46min50s–10h06min50s Brasília, em 19/11/2026.
- Prova às 12h47min18s UTC: RUNNING, relay=true, welcome/waiting,
  áudio habilitado e primeiro; política 73, CREATE=true e refresh=false.
  PID 327 vivo em estado S, com WAITING_OR_HELD, confirmado na segunda Shell
  depois de sair da primeira para Events.
- Próximo passo: Lucas enviar uma NOVA mensagem de TEXTO exatamente oi e
  confirmar enviei no chat. Nenhum greeting ou aceite médico foi simulado.
  Não reiniciar o worker enquanto a janela estiver ativa.

O recebimento do oi, a entrega do áudio, o agendamento e a confirmação ao
paciente ainda dependem da interação real e da leitura dos respectivos estados.
A publicação acima manteve o código b547; o complemento de briefing permanece
separado e não publicado. O guard original encerra o processamento nos últimos
30 segundos da janela. Não reutilizar o helper/run após encerrar.

## Resultado da rodada — verificação às 08h23 de Brasília

A rodada nia-v6-v7-v8-20261119095421 terminou CLOSED, relay=false,
CREATE=false e refresh=false (política 70), sem leases ativos. O processo
encerrou. A conversa permaneceu welcome/waiting, revisão 0, greeting_seen=false.
Não houve tentativa de saída de áudio, outbox V7 ou reserva nesta rodada.

O log contém WAITING_OR_HELD, V7_PRIVATE_DRIVER_HELD_NO_RETRY e
V7_RUN_CLOSED_CREATE_DISABLED, nessa ordem (78 bytes). A última gravação foi
11h21min24s UTC, aproximadamente 29 segundos antes do prazo nominal. O guard
original permite operar até closes_at menos 30 segundos; o loop externo só
testa closes_at. A sequência é compatível com esse encerramento por tempo,
sem evidência de falha antes do primeiro tick ou de recusa Meta de envio.

O primeiro filtro de log omitiu WAITING_OR_HELD por procurar apenas prefixos V*;
a leitura por igualdade exata corrigiu a interpretação. O estado inicial passou
no roundtrip puro de serialização. Nenhum código foi alterado por esse indício.

A consulta Render não retornou logs de POST do callback no intervalo da rodada.
Os dois logs de aplicação encontrados eram de detecção/documentação da porta.
A métrica HTTP filtrada pelo callback também retornou data vazio; isso não
comprova zero requisições. Não foi possível distinguir, pelos registros
disponíveis, oi não enviado de callback não roteado ou recusado.

É necessário saber se Lucas enviou oi ao WhatsApp durante a janela e ficou sem
resposta. Nenhuma nova rodada, tentativa de envio, aprovação médica ou evento
foi iniciada na verificação. Não reutilizar o run nem apagar evidências para
repetir o helper.

## Rodada aberta após a autorização específica — 08h01 de Brasília

- Lucas autorizou expressamente a publicação do receptor e a abertura da rodada
  solo de 20 minutos, somente no seu WhatsApp e na agenda NEXUS — Testes.
- Receptor publicado uma única vez, deploy dep-dbvdcnmk1f9s73c7tcjg,
  confirmado LIVE às 07h59min23s de Brasília. Receptor e worker continuam no SHA
  b547111a4c66cf3464c1a36d64350ae68b4c7efe.
- Como o acesso Google anterior havia vencido durante a espera, o módulo
  original fez uma renovação, com V6_REFRESH_STORED_VERIFIED_NO_CREATE e
  preflight V6_ACCESS_READY_CREATE_STILL_CLOSED. Acesso válido até
  19/11/2026 às 12h00min05s UTC (09h00min05s Brasília).
- O helper revisado foi executado uma única vez. A rodada
  nia-v6-v7-v8-20261119095421 abriu às 11h01min53s UTC e fecha às
  11h21min53s UTC: 08h01min53s–08h21min53s de Brasília.
- Prova às 08h02min52s de Brasília: processo PID 164 vivo em estado S,
  confirmado por segunda Shell depois de sair da primeira; banco RUNNING,
  relay=true; conversa welcome/waiting; política 69, CREATE=true e
  refresh=false. CREATE está restrito à rodada e seus guards originais.
- Abertura com áudio primeiro, sem exceção de skip. Nenhum oi ou aceite médico
  foi simulado. O próximo passo é Lucas enviar oi ao WhatsApp da NIA.
- Não reiniciar o worker durante essa janela. A prova acima confirma execução
  e espera; entrega de áudio, respostas, aceite médico, reserva Google e
  confirmação ao paciente ainda precisam ser observados na interação real.

O complemento de briefing permanece separado e não publicado. Este registro
não declara conclusão ponta a ponta nem entrega do briefing agendado.

## Atualização após a autorização de Lucas — 07h08 de Brasília

- Aplicadas as concessões autorizadas ao usuário de sistema Employee: gerenciar
  o aplicativo NEXUS V6 Teste Isolado; mensagens e visualização dos números da
  conta WhatsApp de teste. O acesso existente à Messaging Account foi preservado.
- Criada credencial SYSTEM_USER de 60 dias, com permissões WhatsApp de
  gerenciamento e mensagens. A Meta também retorna public_profile como escopo
  basal. O primeiro token apareceu indevidamente numa saída de diagnóstico e foi
  revogado de forma específica: success=true, seguido de debug is_valid=false e
  erro 190. Foi gerado e validado um substituto equivalente; nenhum valor de
  credencial é registrado aqui.
- O substituto foi salvo apenas no worker, na chave já existente. O receptor não
  tinha essa chave e não recebeu uma nova. Worker publicado no mesmo SHA b547111,
  deploy dep-dbvciqjm8hqs739k5nkg, confirmado LIVE às 07h03min54s de Brasília.
- No worker novo, a verificação de linha exclusiva retornou true: os dois GETs
  conferiram aplicativos, callback e número fixados pelo código. Síntese e
  reconhecimento de voz carregaram. O manifesto local confirmou 11 mídias
  disponíveis e nenhuma ausente. Esses resultados não comprovam entrega.
- READ privado confirmou vínculo anterior por clínica, agenda, número e HMAC.
  Havia zero rodadas não encerradas, leases ativos, reservas não confirmadas e
  tentativas incertas de saída/mídia V6/V7. Política na revisão 66, CREATE=false,
  refresh=false, paused=false, revoked=false; zero locks de credencial.
- Google verificado às 10h07min39s UTC: acesso válido até 10h41min09s UTC de
  19/11. A validade deve ser conferida novamente antes de abrir a janela; não
  houve outra renovação nesta etapa.
- O binding do receptor foi salvo com Save Only para a rodada
  `nia-v6-v7-v8-20261119095421`, oferta `v8-offer-20261119095421`, preservando
  clínica, remetente e número. A flag V7 já estava habilitada.
- **A publicação do receptor não ocorreu.** A revisão automática recusou o
  clique por considerar que o último sim autorizava Meta/credencial, mas não o
  deploy desse segundo serviço. O modal está preparado para o mesmo SHA b547111.
  Não houve repetição por outra rota. É necessária confirmação explícita dessa
  publicação e da abertura da rodada antes de continuar.
- O helper privado de abertura foi revisado, verifica o SHA, confere o vínculo
  anterior por READ e usa prepare/run originais uma única vez. Sua janela de
  20 minutos começa somente na execução. Ele não foi executado. A exceção de
  pular áudio será removida do ambiente do processo de teste.

Nenhuma mensagem WhatsApp, criação de evento ou abertura de rodada ocorreu
nesta atualização. O complemento de briefing permanece separado e não publicado.

## Base preservada

O ponto de partida é o commit publicado `b547111a4c66cf3464c1a36d64350ae68b4c7efe`.
Receptor e terminal privado do Render foram conferidos nesse SHA. A PR #302
contém uma implementação divergente e não foi usada como base desta alteração.

O código publicado já possui aceite médico para o teste solo e persistência
PostgreSQL. Seus módulos são `v8_live_voice.py`, `v8_review_audio.py` e
`v8_solo_medical_approval.py`, ligados ao fluxo V7. Não se deve inferir ausência
dessas funções apenas do texto antigo da PR #302.

## Diagnóstico inicial no terminal existente, sem envio

- Nenhum processo de atendimento foi encontrado no worker; seu comando principal
  mantém um terminal disponível. A configuração de rodada e as flags de ativação
  do piloto não estavam carregadas.
- As seis execuções mais recentes estavam CLOSED, com relay desabilitado.
  Havia zero leases ativos e nenhuma reserva nessas seis execuções.
- A credencial Meta armazenada era USER, do aplicativo correto NEXUS V6 Teste
  Isolado. O debugger autenticado pelo aplicativo retornou `is_valid=false`,
  erro 190/subcode 463: expiração em 19/11 às 05h00 UTC (02h00 Brasília).
- Essa expiração atual não explica automaticamente a recusa 131005 registrada
  às 22h44 de 18/11, quando a credencial ainda não havia expirado.
- O usuário de sistema existente não possui todos os vínculos necessários ao
  aplicativo V6 e à conta WhatsApp. Atribuições mínimas ficaram preparadas na UI,
  sem salvar, porque o controle de navegador exige confirmação no momento de
  ampliar acesso sensível. Não foi criada credencial de serviço.
- O vínculo Google foi renovado uma única vez pelo módulo original de refresh,
  com resultado `V6_REFRESH_STORED_VERIFIED_NO_CREATE`. O preflight posterior
  retornou `V6_ACCESS_READY_CREATE_STILL_CLOSED`. CREATE e refresh permanecem
  desautorizados, a política não está pausada nem revogada e há zero locks.

Nenhum segredo, telefone de paciente, corpo de mensagem, DSN ou token aparece
neste registro. Nenhum envio WhatsApp ou criação de evento ocorreu no diagnóstico.

## Complemento de briefing preparado

O módulo `scripts/v8_solo_briefing.py` e sua migration incremental adicionam:

- vínculo do resumo à mesma oferta, aceite médico, reserva confirmada e recibo;
- três campos clínicos, com modalidade PREVIEW distinta de SCHEDULED;
- registro explícito NOT_SCHEDULED quando não existe executor para a janela;
- tentativa persistida antes de SEND, sem repetição automática de incerteza;
- confirmação de entrega separada de aceitação da API;
- retenção do callback verificado recebido antes da resposta do POST;
- exclusividade do identificador de mensagem entre prévia e briefing agendado.

O adaptador `active_runtime_readback` usa apenas a reconciliação GET do evento
existente dentro da janela já autorizada. Não reabre CREATE depois de STOP.

## Limites e continuação

Este checkpoint não publica uma nova versão no Render. O complemento ainda
precisa ser ligado ao fluxo, ao receptor de status e a um executor de notificação
do worker existente. Não afirmar que o briefing automático foi entregue.

Os 11 testes unitários do complemento passaram localmente. Os oito cenários
PostgreSQL dependem de um banco descartável chamado `v7_disposable`; o workflow
específico foi adicionado para executá-los sem acessar os bancos reais.

A execução GitHub Actions 44499097486, no commit
`6f1f50da17c92ca6acc18d2fe8acce9c55da80e4`, terminou com `failure` antes de
iniciar qualquer etapa: o job não recebeu runner e a lista de steps está vazia.
Os logs não estavam disponíveis; o conector não permite ler a URL da anotação e
o navegador não possui sessão GitHub autenticada. O motivo não foi confirmado.
Não atribuir a falha ao código ou a cobrança sem evidência. Os oito testes de
banco continuam sem execução comprovada. Não houve repetição do workflow.

Execução: https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/44499097486

A próxima ação externa é concluir o acesso de serviço no app correto após a
confirmação exigida pela ferramenta, atualizar somente o segredo correspondente
e verificar uma resposta simples antes de testar áudio. Preservar o SHA publicado
ao atualizar configuração; não usar deploy do HEAD antigo por engano.
