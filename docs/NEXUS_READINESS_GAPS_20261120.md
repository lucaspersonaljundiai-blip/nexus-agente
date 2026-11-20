# NEXUS — revisão independente de prontidão

Data: 20/11/2026, 17h de Brasília. Base examinada: commit
`f30304c7c7908d2d65ffb2108aeabc498dd94587` da branch
`work/v8-stabilization-20261119`, além da configuração do worker existente.

## Conclusão

A base de agendamento e os componentes de voz podem ser reaproveitados. O
programa publicado continua sendo um teste solo com uma linha, um participante
e uma agenda de testes fixados. A correção da escolha de formato é necessária,
mas não basta para liberar a operação com pacientes e profissionais distintos.

A inspeção inicial foi somente de leitura. Na continuação autorizada foram
criados `scripts/v8_intake_audio.py` e `tests/test_v8_intake_audio.py`, além deste
relatório. Não houve alteração de banco, variáveis, serviços ou provedores,
publicação nem envio de mensagens por esta revisão. A integração do modo e do
worker ocorre separadamente.

## Mapa das pendências concretas

| Área | Base aproveitável | Trabalho necessário para a sessão atual |
| --- | --- | --- |
| Abertura e modo | Pergunta de modo e gravações V7/V8 | Estado versionado, preferência persistida, áudio entregue antes de imagem/pergunta, retomada sem duplicar |
| Resposta por voz | `v8_live_voice.py`: download validado, Opus, Whisper local e escolhas limitadas | Vincular ao prompt atual e persistir prova da interpretação; inicializar e medir o modelo no worker atual |
| Voz da NIA | 11 arquivos de áudio verificados localmente | Integrar os fixos; resolver voz das confirmações e textos variáveis sem anunciar o timbre sintético legado como aprovado |
| Cancelamento/remarcação | Pipeline V3 com confirmação, origem, bloqueio de ocupação, ETag e reconciliação | Adaptar origem da reserva V8 e comandos autenticados; o módulo antigo só cobre a primeira alteração |
| Briefing T−10 | Fila durável, tentativa única e recibos em `v8_solo_briefing.py` | Adaptar a evidência V8, ligar dispatcher e receptor de status, consultar evento atual e invalidar envio após mudança |
| Profissional real | Vínculos de clínica/profissional e filtros de papéis em bases antigas | Rota independente do paciente, destinatário verificado e aprovação autenticada do profissional |
| Atendimento real contínuo | Worker persistente e registros de sessão | Criação/roteamento de atendimentos por paciente, catálogo e expediente reais, configuração e consentimento da agenda da clínica |

## 1. Voz: o que está disponível e o que não está comprovado

**Atualização fornecida por Lucas em 20/11/2026:** o serviço é **GeraMaker**
e o print mostra a voz **Patrícia** selecionada. O identificador da voz,
modelo e ajustes completos ainda não foram recuperados. A documentação
[oficial de MCP](https://www.geramaker.com.br/documentacao/mcp) descreve uma
integração beta para gerar narrações com os créditos da conta; a liberação
da conta e o funcionamento autenticado ainda precisam ser conferidos.
A abertura e o fallback aprovados devem ser reutilizados, sem nova geração.

O carregador `load_audio_release(..., v8=True)` validou **11 arquivos de áudio**
pelos bytes e hashes fixados. A abertura aprovada tem 301.235 bytes e SHA-256
`66fc530270087d83442a749197edfaf645044a696f99f4ea5fdc14db11f47e3f`.
O fallback fornecido por Lucas tem 88.692 bytes e SHA-256
`73b51a99c87d795c519dcf486d7d851a18adf7d49fe0b5e3b3fff31bd752d973`.
Os demais estágios incluem motivo, visita, exames, tipo de exame, consulta de
horários, escolha, confirmação do resumo, reserva confirmada e encerramento.

Os arquivos fixos não cobrem todas as confirmações de respostas e os horários
variáveis. `scripts/v8_review_audio.py` sintetiza esses textos com
`pt-br+f3` do eSpeak. Esse código não comprova uma voz natural nem corresponde,
por si só, ao timbre aprovado das gravações. A integração deve separar a
capacidade técnica de narrar da aprovação de qualidade da voz. Para uma voz
externa já contratada, ainda é necessário identificar o serviço/voz e verificar
o acesso existente; esta revisão não presumiu conta, assinatura ou autorização
de envio de dados a outro fornecedor.

### Autoridade de áudio preparada nesta continuação

`scripts/v8_intake_audio.py` agora oferece seleção e verificação da mídia sem
sintetizar, subir arquivos, enviar mensagens ou renovar registros. A seleção
da abertura e do fallback usa os originais V8. As quatro perguntas usam os
arquivos fixados pelo release V7/V8. Cada resolução verifica novamente os
bytes locais, a linha READY correspondente da tabela existente e os metadados
Meta por GET, incluindo identificador, hash, tamanho e MIME de MP3. A validade
continua limitada a 29 dias desde o registro original; verificar não estende
o prazo. Redirecionamentos e tentativas automáticas adicionais são recusados.

O descritor histórico tem exatamente versão, estágio, hash, tamanho, media ID
e vencimento. `validate_descriptor_for_snapshot` também vincula o áudio à
escolha ou ao resumo exato, sem rede ou relógio. Isso impede usar uma gravação
aprovada de “Limpeza” como confirmação de “Avaliação”, mesmo que ambas pertençam
ao estágio de revisão do motivo.

O catálogo `APPROVED_NARRATIONS` está deliberadamente vazio: não foi criada
nenhuma aprovação de voz. `readiness(root)` verifica os **11 arquivos fixos** e
informa **41 textos de intake sem narração natural aprovada**: 11 confirmações
individuais e 30 combinações do resumo final. As mensagens variáveis da sessão
também continuam bloqueadas para áudio em sete tipos de resposta: retomada,
oferta de horários, revisão da escolha, espera de aprovação, renovação,
confirmação de reserva e status. O relatório de prontidão retorna `ready=False`
e `APPROVED_NARRATION_REQUIRED`; não anuncia atendimento completo em áudio.

`COMPLETE` não precisa de um áudio separado: o worker promove o intake para a
sessão. A revisão enviada ao profissional não herda a preferência de áudio do
paciente. `resolve_session` recusa a narração ainda não aprovada antes de
qualquer I/O. O código antigo de eSpeak não é utilizado como alternativa.

A Meta aceita MP3 como áudio básico. A opção `voice: true` exige OGG/OPUS.
Portanto os MP3 originais podem ser mantidos sem conversão, enviados como áudio
básico. Mensagens interativas possuem cabeçalho de imagem, texto, documento ou
vídeo; o áudio deve ter envio e recibo próprios. Para respeitar a ordem pedida,
é preciso esperar o callback de entrega do áudio antes de enviar a imagem com
a pergunta e os botões. A ordem dos POSTs sozinha não garante essa sequência.

Fontes primárias consultadas em 20/11/2026:

- [Meta: Audio messages](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/audio-messages/)
- [Meta: Interactive reply buttons](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/interactive-reply-buttons-messages/)
- [Meta: Service messages — delivery sequence](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/send-messages/)

## 2. Reconhecimento: contexto e recursos

O reconhecedor existente fixa um modelo e verifica seu SHA-256. Limita a nota a
2 MiB e 30 segundos, exige Opus mono, verifica os hashes informados no webhook
e nos metadados e restringe a URL de download. A transcrição local é convertida
apenas em uma escolha conhecida. Esses componentes são úteis para o novo fluxo.

O caminho antigo `V7PgConversation._receive_voice` aceita uma nota sem citação
de mensagem quando ela chega numa janela curta. Reutilizar essa regra sem
adaptação pode associar uma resposta atrasada a uma pergunta nova. A assinatura
Meta prova a origem dos bytes, mas não cria uma ligação que o usuário não enviou.

Para o intake novo, a prova de voz deve incluir evento autenticado, remetente,
linha, estágio/revisão, recibo do prompt, contexto quando presente e tempo
compatível. O reconhecimento e seu resultado precisam ficar vinculados a essa
prova, separados de um clique Meta. Uma ação não pode ser fabricada com um token
de botão para representar a transcrição. Uma corrida entre áudio e botão deve
aceitar apenas a transição que ainda corresponda à revisão atual. Confirmações
de reserva e aprovação profissional continuam distintas.

O serviço consultado usa o build
`python -m pip install -r nexus_integrado/requirements-hosted-demo.txt` e o start
`python -u -m scripts.v8_session_worker`. Esse requirements inclui eSpeak,
lameenc, PyAV e pywhispercpp. O plano informado é **0,5 CPU / 512 MB**; isso é
configuração observada, não prova de capacidade para o modelo.

No commit publicado examinado, `prepare_recognizer()` é chamado pelo driver
antigo, não pelo worker durável. Na integração local desta continuação, o
worker passou a preparar o reconhecedor quando o modo de áudio está habilitado
e somente após a verificação de um release completo de voz aprovada. Esse
release ainda está incompleto; a preparação do modelo não foi executada nesta
revisão. O modelo fica em `~/.cache/nexus-v8-voice`. A documentação do Render
informa que arquivos criados durante a execução podem desaparecer em reinícios
e deploys sem disco persistente. É necessário testar a partida limpa e a
inferência nesse plano, incluindo tempo e memória. A opção inicial deve usar a
infraestrutura existente, sem presumir necessidade de upgrade ou contratar disco.

Fonte: [Render: Persistent disks](https://render.com/docs/disks).

## 3. Cancelamento e remarcação

O Git completo contém módulos que não estavam na cópia local parcial:

- `nexus_integrado/nexus_adaptacao/pilot_cancel_worker_v3.py`;
- `nexus_integrado/nexus_adaptacao/family_cancel_integration_pg.py`;
- `nexus_integrado/nexus_adaptacao/family_reschedule_target_pg.py`;
- `nexus_integrado/nexus_adaptacao/pilot_cancel_finalize_v3.py`.

Eles não são apenas simulações: compõem confirmação autenticada, origem CREATE
V3, reserva de origem/destino, concorrência por profissional, ETag e finalização
durável. Operações incertas exigem reconciliação e não são tentadas de novo
automaticamente. O destino da remarcação é revalidado com disponibilidade fresca.

Porém exigem registros `nexus_family_*`, `trinity_test_booking_claim` e
`morpheus_changes_v1`, além de origem V3 e revisão inicial. A sessão V8 usa outra
linhagem. Não se deve criar retrospectivamente uma origem V3 para encaixar uma
reserva atual. A adaptação precisa partir da prova real da reserva V8 e manter
essa identidade. O fluxo atual também não tem estados de cancelamento/remarcação;
`OriginalCalendarProvider._read_access` exige essas operações fechadas no perfil
solo. Não basta ligar uma flag.

O mecanismo de cascata em `workflow.py` é explicitamente offline, em memória e
protegido por lock de um único processo. Suas regras são reutilizáveis; ele não
constitui a execução durável de uma fila de espera em produção.

## 4. Briefing e profissional

`v8_solo_briefing.py` diferencia prévia imediata de envio agendado, valida os
três campos clínicos, exige leitura recente do evento e persiste ATTEMPTED antes
do envio. O callback pode chegar antes da resposta do POST e possui vínculo
próprio. Sem executor que cubra a janela, a fila registra `NOT_SCHEDULED`.

A consulta de evidência ainda faz join com conversas V7 e aprovações médicas do
teste antigo; o identificador do run também segue esse modelo. Falta um adaptador
para a reserva V8, ligado ao loop existente e ao receptor de status. O aviso deve
ser invalidado se a consulta for cancelada ou remarcada. O GET de reconciliação
do evento deve ter autorização de leitura própria, sem reabrir CREATE só para
permitir a notificação.

A janela WhatsApp é por destinatário. Fora das 24 horas após uma mensagem desse
destinatário, a Meta exige template aprovado. A janela do paciente não abre a do
profissional. Esse requisito afeta o briefing T−10 de consultas futuras e é
diferente da validade da sessão e do consentimento Google.

Fonte: [Meta: Service messages — customer service windows](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/send-messages/).

## 5. Dados e configuração para operação real

**Atualização do escopo em 20/11/2026:** Lucas definiu a **Clínica fictícia
Lucas**, de **Odontologia**, para a demonstração. O teste continua com os
recursos isolados existentes; a ausência de uma clínica real não é motivo
para interromper esta demonstração. Os requisitos desta seção para produção
continuam aplicáveis quando houver uma clínica e pacientes reais.

No código examinado, `v8_session_wsgi.py`, `v8_session_store.py` e
`v8_session_flow.py` fixam o mesmo participante nos papéis de paciente e
profissional de teste. O roteamento usa uma sessão específica da configuração.
`test_candidates()` gera três intervalos futuros de 30 minutos e o adapter
confere a agenda “NEXUS — Testes”. Isso não representa um expediente clínico.

A passagem para a operação real precisa de configuração validada da clínica,
número de WhatsApp, destinatário profissional, agenda, serviços/durações,
intervalos de trabalho e fuso. Primeiro devem ser procurados os dados e acessos
já fornecidos; pedir ao usuário somente o que realmente faltar. Não atribuir
por padrão a agenda pessoal ou o número do teste a uma clínica real.

A demonstração foi definida posteriormente como Clínica fictícia Lucas,
de Odontologia; não há clínica real escolhida para produção. O serviço de
voz foi posteriormente identificado pelo print como GeraMaker / Patrícia.
O número pessoal de Lucas permanece identificado como destinatário de teste;
isso não autoriza tratá-lo como o número comercial de uma clínica.

Também são necessários atendimento por remetente em vez de sessão única e
permissões do profissional distintas das do paciente. Retirar os rótulos de teste
sem fazer essa adaptação não habilita produção. A duração do consentimento Google
não é renovada pela chegada de uma mensagem nem pela existência do worker.

## Validação executada nesta revisão

- Carregamento local dos 11 áudios V8: hashes e bytes válidos.
- Comando: `python -m unittest tests.test_v8_recorded_opening tests.test_v8_live_voice tests.test_v8_solo_briefing`.
- Resultado: **33 casos enumerados, 25 executados com sucesso e 8 PostgreSQL
  pulados** por ausência da configuração do banco descartável neste processo.
- Autoridade de áudio nova: **24 testes executados com sucesso**, com arquivos
  locais reais e PostgreSQL/HTTP simulados. Cobrem ausência de aprovação,
  correspondência exata dos 41 textos, pinos, MIME, troca de gravação entre
  escolhas, TTL, revogação, integridade, redirecionamentos e sigilo de erros.
  A cobertura completa dos 41 textos de intake, simulada apenas em arquivos
  temporários, também foi comprovada insuficiente para liberar as sete classes
  de mensagem de sessão que ainda dependem de voz aprovada.
- Regressão conjunta de áudio, abertura gravada, imagem e protocolos intake
  V1/V2: **92 testes executados com sucesso, sem pulos**, pelo comando
  `python -m unittest tests.test_v8_intake_audio tests.test_v8_recorded_opening tests.test_v8_session_image tests.test_v8_intake_protocol tests.test_v8_intake_mode`.

Esses resultados não comprovam inferência acústica real, uso de memória no
Render, entrega WhatsApp, briefing T−10 ou operações Calendar. As provas finais
devem cobrir reinício durante espera, callback antecipado/duplicado, resposta
atrasada, áudio incompreensível, corrida áudio/botão, reserva sem duplicação,
conflito ao remarcar, cancelamento vinculado ao evento certo e entrega real ao
profissional. Os testes PostgreSQL devem usar exclusivamente o banco descartável.

## Sequência mínima recomendada

1. Concluir escolha de formato e entrega de mídia versionadas; preservar os
   atendimentos já existentes.
2. Validar áudio no worker atual e os dois caminhos reais com Lucas.
3. Integrar alterações de reserva e briefing à mesma prova V8, com testes de
   concorrência e recuperação no banco descartável.
4. Configurar os dados reais que estiverem disponíveis e realizar uma prova
   controlada com paciente e profissional em destinatários distintos.
5. Liberar atendimento real somente após verificar essas etapas operacionais.

Esta revisão não estima porcentagem de conclusão nem substitui evidência real
por contagem de testes simulados.
