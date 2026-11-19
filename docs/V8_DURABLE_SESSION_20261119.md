# V8 — sessão durável de 24 horas: checkpoint e operação

> **Atualização mais recente — imagem da NIA (19/11, 20h43 de Brasília):** o código `bfab8468fa2615976a70b9ea175cb40872a02731` está ativo nos dois serviços, com imagem habilitada no worker para novos planos. Os sete recibos anteriores e o agendamento foram preservados. Consulte [o checkpoint da imagem](V8_NIA_IMAGEM_20261119.md) para implantação, testes e evidências. Os checkpoints abaixo mantêm o registro das etapas anteriores.

Data do checkpoint: 19/11/2026. Escopo: Option A autorizada para o teste solo de
Lucas, em texto, no calendário isolado já existente. Este documento descreve a
implementação, o procedimento operacional e o resultado real do teste. Auditoria
do agendamento: 19/11/2026 às 22:38:37 UTC (19:38:37 em Brasília). Os dados de
ativação abaixo são históricos; o estado atual foi conferido no banco operacional,
nos recibos de execução e nos callbacks assinados do WhatsApp.

## Estado deste checkpoint

| Etapa | Evidência disponível | Estado |
|---|---|---|
| Implementação da sessão, protocolo, receiver, worker e Calendar adapter | Base `ac62deb` e refinamento `94b572f6de4212dab66d85556929230009d575c0`, publicado e ativo nos dois serviços | Implantada |
| Primeira execução no ambiente PostgreSQL descartável | 142 testes aprovados, sem skips; inclui os 25 casos PG iniciais do store | Comprovada pela execução informada pela coordenação |
| Regressão legada | 98 testes aprovados em execução separada | Comprovada pela execução informada pela coordenação |
| Gate original da base, compatibilidade UTC e composição PG | **261 testes aprovados em 179,049 segundos, OK, exit 0, zero skips**, no PostgreSQL `v7_disposable` do Render; 158 do grupo novo, incluindo 28 PG, e 103 legados; inclui 2 casos de composição e 13 de ACL | **Concluída pela execução confirmada pela coordenação** |
| SHA atual publicado e revisão dos dois serviços | `94b572f6de4212dab66d85556929230009d575c0`; ambos os deploys do refinamento `live` | **Concluída** |
| Migração de sessão no banco operacional isolado | `V8_SESSION_MIGRATION_APPLIED`; conector runtime validado após a aplicação | **Concluída** |
| Adoção do questionário real | `ADOPTED`, sessão `v8s-solo-20261119-a`, um evento `LEGACY_ADOPTED`, prazo original conferido | **Concluída** |
| Ativação do receiver/worker | Bindings preservados; supervisor atualizado em `BOOKED`; receptor atualizado e ativo | **Concluída** |
| Primeira mensagem real e sequência dos dois papéis | Oferta, seleção, confirmação do paciente e aprovação profissional reais; três provas distintas revalidadas com os prompts aceitos | **Concluída** |
| Agendamento real do teste | Sessão, claim e ledger em `CONFIRMED`; um único booking, configuração consistente, epoch e run encerrados | **Concluído: 19/11, 19h–19h30 de Brasília** |
| Confirmação final no WhatsApp | Uma mensagem canônica aceita e callback `delivered` assinado para o mesmo ID; entrega às 17h39min42s de Brasília | **Entregue; leitura não atestada** |

## Refinamentos desta revisão

O código `94b572f6de4212dab66d85556929230009d575c0` acrescenta duas correções
ao fluxo concluído, sem migração ou mudança de permissões.

- **Consulta informativa:** `status`, `situação` e `meu horário`, incluindo as
  variantes sem acento e o plural de horário, geram a intenção autenticada
  `QUERY`. A resposta usa o estado atual; em `BOOKED`, conserva o comprovante.
  A consulta não fornece seleção, confirmação, aprovação nem renovação.
- **Primeiro contato apenas consultivo:** se a sessão inicial ainda não tinha
  recebido uma continuação, a consulta deixa a sessão aguardando `continuar`,
  inclusive após reinício. Ela comprova uma janela de mensagens do usuário,
  mas não inicia por si uma consulta à agenda.
- **Trabalho anteriormente autorizado:** a consulta pura não executa a agenda
  naquele ciclo. Uma aprovação já registrada permanece válida sob os controles
  originais para o ciclo seguinte; uma continuação ou ação validada no mesmo
  lote também conserva sua autoridade.
- **Motivo de indisponibilidade:** novos conflitos explicam que o horário
  escolhido não está mais disponível. O aviso novo exige
  `reason_message_version=1`, introduzido somente no novo conflito, e a versão
  participa da identidade da mensagem. Avisos antigos conservam texto, chave
  e token, evitando repetição ou invalidação de botões já enviados.

Foram aprovados **59 testes focados**: 35 de protocolo e 24 de worker, com portas
sintéticas para integrações externas. O comando foi:

```bash
PYTHONDONTWRITEBYTECODE=1 python -m unittest \
  tests.test_v8_session_protocol tests.test_v8_session_worker -q
```

A revisão independente comparou **20 planos canônicos** com o protocolo
anterior publicado: payload, ações, tokens, chave e prazo permaneceram iguais.
Os testes novos cobrem consulta duplicada, reinício após persistir a consulta,
consulta sem continuação por dois ciclos, as duas ordens de consulta e
continuação no mesmo lote, preservação de aprovação anterior e consulta após
`BOOKED` sem outro booking ou reenvio da mensagem final. Callbacks de entrega
continuam separados de mensagens do usuário.

Os 59 testes desta revisão não devem ser somados ao gate anterior de 261 como
se fossem casos todos distintos. O teste real auditado acima usou o código
anterior `ac62deb`; o refinamento preserva seus dados e recibos.

### Implantação e conferência após a atualização

O worker foi atualizado primeiro e ficou `live` às **19h54min23s de Brasília**;
o receiver ficou `live` às **19h56min19s**. Ambos executam o mesmo SHA `94b572f`,
na branch existente, com auto-deploy desligado e os planos de infraestrutura
preservados.

O encerramento do supervisor anterior foi registrado às 19h56min23s. Durante
a transição, o lock de liderança coordenou a sobreposição temporária. A leitura
no novo worker às **19h56min44,959591s** confirmou `BOOKED`, um único claim
confirmado, o payload canônico original aceito e uma única mensagem `confirmed`.
Os sete envios totais continuam `ACCEPTED`; run e epochs estão fechados, sem
lease ativa, e a política 84 continua com CREATE e refresh desligados.
O heartbeat seguinte, às 19h57min22s, mostrou somente a nova instância em
`V8_SESSION_BOOKED`.

As três novas expressões foram verificadas pelo parser implantado com envelopes
sintéticos, sem envio. Até essa checagem havia zero eventos reais `STATUS_QUERY`
da nova função; a entrega real comprovada é a confirmação do agendamento,
registrada na seção seguinte. Não foi criada entrada fictícia no inbox para
simular uma mensagem do usuário.

![Refinamento ativo e reserva preservada](evidence/NEXUS_V8_refinamento_20261119.jpg)

## Resultado real auditado

A sessão `v8s-solo-20261119-a` chegou a `BOOKED`, geração 1, revisão 10.
O intervalo reservado foi **19/11/2026, das 19h às 19h30, horário de Brasília**.
A verificação foi posterior ao fim desse intervalo; ela comprova o agendamento
de teste e seus recibos, sem afirmar comparecimento ou atendimento realizado.

| Etapa | Horário de Brasília em 19/11/2026 | Evidência |
|---|---|---|
| Escolha do paciente | 17:38:36 | Envelope assinado e botão `SELECT` vinculados ao prompt aceito |
| Confirmação do paciente | 17:38:56 | Evento distinto `CONFIRM`, mesmo intervalo e geração |
| Aprovação no papel profissional de teste | 17:39:10 | Evento distinto `APPROVE`, dentro do prazo profissional |
| Reserva verificada no executor original | 17:39:39,476691 | Recibo persistido `CONFIRMED`, com o mesmo evento no ledger e claim |
| Confirmação aceita pela Meta | 17:39:41,955130 | Um único outbox `confirmed`, payload canônico conferido |
| Confirmação entregue | 17:39:42 | Callback `delivered` com HMAC válido e ID da mesma mensagem |

A auditoria conferiu os 19 envelopes persistidos e as três ações históricas
contra os respectivos prompts `ACCEPTED`, tokens, contexto e instante original.
O prazo profissional já decorrido no momento da auditoria não foi usado para
invalidar uma aprovação tempestiva, nem para autorizar uma nova operação.

O run `nia-v6-v7-epoch-04df9b93269deffb93ff44cc` está `CLOSED`, relay desligado;
o epoch de booking está `CLOSED/CONFIRMED`. As duas leases foram liberadas e não
há lease ativa. A política observada estava na revisão 84, com CREATE e refresh
desligados. Não houve repetição do booking nem da confirmação final. Há ainda um
recibo `status` aceito às 18h53min20s, posterior ao agendamento.

Uma tentativa adicional de obter acesso para um GET do evento retornou
`TOKEN_UNAVAILABLE`: a credencial usada na execução já havia vencido. A auditoria
não renovou a credencial nem chamou o executor. Portanto, o comprovante acima
é o recibo da verificação real ocorrida durante a reserva, confirmado nos
registros persistidos; esta revisão não atesta um GET novo do evento às 19h38.

Registro sanitizado: [auditoria do booking](evidence/NEXUS_V8_booking_audit_20261119.json).
Não contém tokens, DSNs, número de telefone, envelopes brutos nem respostas
clínicas.

As execuções de testes acima são registros separados; os totais não devem
ser somados como se todos os casos fossem distintos. A primeira execução de 142
casos ocorreu no ambiente com PostgreSQL e inclui testes puros. Ela não significa
que existam 142 testes de integração PG nem que tenha ocorrido um envio ou
agendamento real. Os testes de composição usam portas sintéticas para Meta e
Calendar, com persistência PostgreSQL real.

O gate final usou o overlay de SHA-256
`d1636c39b2ae3dfbef1954d596fd467d0b5178e57a2dd4624526ce4c72f44b84`.
Esse hash identifica o pacote de validação; não é SHA Git nem recibo de deploy.

## Ativação inicial verificada em 19/11/2026 — histórico das 16h37

O worker existente `srv-dbrclc56e07s73b94ceg` executa uma única instância de
`python -u -m scripts.v8_session_worker`. O primeiro log de espera foi
`V8_SESSION_WAIT_USER_MESSAGE` às 19:36:23.855928821 UTC. O receiver existente
`srv-dbt3p661egvs73fb8q7g` conserva o entrypoint Gunicorn e o callback previamente
configurado. Os dois serviços usam a branch `work/v8-stabilization-20261119`,
com auto-deploy desligado e o mesmo SHA de código validado.

A mudança da referência do serviço foi necessária: a atualização de variáveis
pelo caminho operacional observado disparou uma implantação da antiga branch
configurada, apesar do deploy anterior por SHA específico. A referência dos
serviços foi então alinhada à branch V8 e ambos foram implantados novamente.
A branch histórica V7 no GitHub não foi alterada. Em futuras mudanças de
configuração, conferir a branch e o SHA efetivamente implantado antes de liberar
atendimento; auto-deploy desligado não impediu aquele deploy de configuração.

A migração foi aplicada antes da ativação do supervisor. A adoção conferiu a
linhagem e preservou as duas execuções antigas como `CLOSED`, relay desligado.
A configuração viva não conserva `NEXUS_V8_SESSION_ADOPTION_APPROVED`; a opção
foi usada somente pelo comando de adoção. A leitura operacional inicial encontrou
uma sessão, geração e revisão zero, um evento de adoção e nenhum envio ou booking.

O acesso Calendar passou por uma única renovação legítima da credencial vencida,
registrada no epoch `v8refresh-b92c0187c215049b373bafdaf6dcea87`, encerrado como
`CLOSED`. A consulta real de disponibilidade retornou três candidatos de teste
às 19:31:40.370420 UTC. Essa consulta foi um preflight: o worker consulta de novo
quando a mensagem real chega e antes da escrita. Nenhum horário foi reservado nesse preflight.
A política observada depois do refresh está na revisão `80`, com CREATE e
refresh desligados fora de uma execução autorizada. O vencimento do consentimento
continua `2026-11-20T00:58:25.917634+00:00` (**19/11 às 21:58:25 em Brasília**).
O prazo do questionário é posterior e não amplia esse consentimento.

Na checagem inicial, `/healthz` respondeu 200 com a categoria estática esperada.
GETs sem credencial para `/webhooks/whatsapp/v8` e para o callback preservado
`/webhooks/whatsapp/v6` responderam 403 `DENIED`, como esperado. Isso confere a
rota habilitada e a recusa de chamadas sem verificação; não substitui um envelope
real da Meta. O estado naquele momento era `WAIT_USER_MESSAGE`. A sequência real descrita
no início deste documento ocorreu depois, com entradas assinadas e aprovação
profissional registradas.

![Implantação ativa e supervisor aguardando mensagem real](evidence/NEXUS_V8_ativa_20261119.jpg)

## Comportamento autorizado

A sessão mantém o questionário já confirmado durante **24 horas contadas da
confirmação original**. Recomeçar um processo, renovar uma oferta ou renovar uma
credencial não altera esse prazo. A adoção não copia oferta, seleção, aprovação,
reserva ou recibo de envio do teste anterior.

A linhagem permitida pelo bootstrap é exata:

| Campo | Valor técnico |
|---|---|
| Origem do questionário | `nia-v6-v7-v8-20261119123938` |
| Rodada que recebeu a retomada anterior | `nia-v6-v7-v8-20261119162211` |
| Revisão da origem | `21` |
| SHA-256 canônico da origem | `ae62661d7780591ea2178776614192ce5e4d3bbd33a07ea52fda40a38d8ff2b9` |

O store confere os hashes da origem e do estado transferido, a linha de
`intake_resumptions`, a completude do questionário e os vínculos de clínica,
remetente e calendário. Exige ambos os runs `CLOSED`, relay desligado, abertura
recebida e confirmação final persistida. Também exige ausência de booking,
aprovação profissional legada, lease ativo, oferta ainda válida e tentativas
incertas nos registros examinados. Origem, rodada retomada e ledger de
transferência permanecem intactos. Uma segunda adoção da mesma linhagem não cria
outra sessão.

O `confirmed_at` vem da confirmação final autenticada e persistida no intake
original; `expires_at = confirmed_at + 24 horas`. O novo registro inicia em
`NEEDS_OFFER`, geração zero, com as respostas e o modo preservados. Este fluxo
foi limitado ao modo texto escolhido no teste. O estado inicial não inventa uma
mensagem recente do WhatsApp: `last_user_at` começa vazio.

Referências: [bootstrap](../scripts/v8_session_bootstrap.py),
[store](../scripts/v8_session_store.py) e
[migração](../migrations/v8_durable_session.sql).

## Prazos separados

| Prazo | Origem e efeito |
|---|---|
| Validade do questionário | Confirmação original + 24 horas; imutável |
| Janela para envio no WhatsApp | Última mensagem real do remetente, verificada por assinatura, + 24 horas; callbacks de status não a abrem |
| Oferta ao paciente | Até cinco minutos, limitada também pelo fim da sessão |
| Aprovação profissional | Após a confirmação do paciente, até o menor entre o fim da sessão e cinco minutos antes do horário escolhido |
| Epoch de escrita Calendar | Curto, separado da sessão; o adapter usa no máximo dez minutos e exige espaço suficiente, dentro das restrições originais |

Uma confirmação do paciente feita dentro do prazo mantém sua validade para a
análise profissional mesmo depois de terminar o prazo da oferta. Se o prazo
profissional expirar, a sessão pede renovação; não converte a demora em aprovação.
Uma oferta expirada também exige ação explícita para consultar e apresentar
horários novos. Nenhuma renovação amplia a validade do questionário.

Os candidatos atuais são três intervalos futuros de trinta minutos no calendário
isolado. O worker os consulta antes de apresentar a oferta. A aplicação deste
checkpoint não inclui o módulo DAY→TIME bloqueado nem representa conclusão de
todas as funcionalidades V8.

Referências: [FSM](../scripts/v8_session_flow.py),
[coordenador](../scripts/v8_session_worker.py) e
[Calendar adapter](../scripts/v8_session_calendar.py).

## Papéis e provas de autorização

No teste solo, o mesmo número previamente vinculado de Lucas recebe mensagens
identificadas como **Paciente — teste** e **Profissional — teste**. A identidade positiva
dos dois papéis precisa coincidir com o vínculo autorizado. A opção de revisão
solo é explícita no ambiente e fica registrada na sessão; o número completo não
é reproduzido neste documento.

Há três eventos distintos necessários para reservar:

1. `PATIENT / SELECT`: escolha de um intervalo da oferta atual.
2. `PATIENT / CONFIRM`: confirmação posterior desse mesmo intervalo.
3. `PROFESSIONAL_TEST / APPROVE`: aprovação explícita da solicitação confirmada.

Cada evento passa pela assinatura Meta, identidade do remetente, digest do evento,
token do botão, papel, geração, prazo, contexto da mensagem e recibo do prompt
correspondente. O worker revalida o envelope bruto recebido pelo receiver. Um
texto livre como “sim” não substitui a aprovação profissional. A ação `CHANGE`
permite ao paciente ou ao profissional do teste pedir outro horário nas fases
previstas. `RENEW`, ou o texto de continuidade aceito pelo protocolo quando a
fase exige renovação, inicia uma nova consulta de horários.

Antes da operação Calendar, a admissão relê a sessão e o claim global sob lock,
compara a prova do pedido e reconstrói os três prompts canônicos a partir dos
recibos `ACCEPTED` e dos envelopes assinados. O prazo original de cada ação é
conferido. A precisão em segundos dos timestamps Meta é tratada com a mesma
tolerância curta do protocolo, sem ampliar o prazo da sessão ou do pedido.

Referências: [protocolo](../scripts/v8_session_protocol.py),
[evidência de agendamento](../scripts/v8_session_evidence.py) e
`authorize_booking` no [worker](../scripts/v8_session_worker.py).

## Persistência e execução única

As novas tabelas ficam em `nexus_v7_test` e usam o prefixo `v8_session_`:

| Tabela | Responsabilidade |
|---|---|
| `sessions` | Identidade, respostas e prazo imutáveis; fase, geração e revisão por CAS |
| `inbox` | Bytes recebidos, assinatura e digest; inclusão única, sem edição ou exclusão pela aplicação |
| `events` | Histórico imutável de adoção, transições, processamento e epochs |
| `outbox` | Payload e ações exatos, chave semântica única, tentativa e recibo |
| `booking_claims` | Uma única reserva de execução por sessão, independente do número de reinícios ou runs |
| `epochs` | Configuração e progresso dos trabalhos externos, incluindo recibo de política e resultado |

O outbox percorre `PLANNED → ATTEMPTED → ACCEPTED/REJECTED/UNKNOWN`.
`ATTEMPTED` precisa ter seu commit reconhecido antes do único POST. Um plano
ainda não tentado pode ser retomado se contexto e prazos continuarem válidos.
`ATTEMPTED`, `UNKNOWN` e resultados de commit incertos exigem revisão; reiniciar
o worker não concede outra tentativa. `ACCEPTED` registra a aceitação pela Meta,
sem afirmar leitura pelo destinatário.

As transições usam revisão exata, vinculam as provas ao inbox e registram o
processamento de cada entrada uma vez. Um advisory lock por sessão impede dois
workers de executarem simultaneamente o mesmo ciclo. O estado confirmado ou
incerto de booking não pode voltar a uma sessão disponível para outra reserva.

Para agendar, o adapter registra primeiro o epoch, depois exige o claim global
vinculado ao mesmo run, operação, binding e intervalo. Só então segue os caminhos
originais de provisionamento, START, lease, verificação fresca de disponibilidade,
criação e verificação do evento. O prefixo `nia-v6-v7-epoch-` identifica uma
execução curta nova; ele não reabre nem reutiliza as rodadas históricas.

O resultado `BOOKED` exige recibo Calendar verificado no caminho de execução.
O bloco de encerramento tenta o STOP original com a configuração e a revisão
exatas. Se o evento já foi confirmado e o STOP ficar pendente, o fato do booking
é preservado e o epoch permanece para revisão. Nunca se cria um segundo evento
para resolver uma dúvida sobre o primeiro.

## Acesso Calendar e credenciais

O questionário durável não mantém CREATE aberto por 24 horas. Cada execução
mantém os controles originais de consentimento, calendário exclusivo, escopos,
metadados do calendário de teste, token válido, janela curta, revisão de política
e lease. O adapter limita a janela também pelo vencimento da sessão, da política
e da credencial; falta de tempo suficiente impede a execução.

O refresh usa exclusivamente o mecanismo privado já existente e a flag própria.
A elegibilidade mantém as regras originais: credencial suficientemente expirada,
runs fechados, CREATE desligado e ausência de I/O pendente. O epoch de refresh é
vinculado ao hash da versão cifrada da credencial; não armazena os tokens.
Resultado incerto bloqueia repetição. Refresh não prorroga consentimento. Um
resultado `ACCESS_RENEWAL_REQUIRED` depende da recuperação legítima do acesso ou
do consentimento necessário e não deve ser resolvido alterando prazos em SQL.

Nenhum serviço pago adicional faz parte desta mudança.

## Configuração privada

Valores de credenciais, chaves, números, IDs de conta e DSNs devem permanecer na
custódia já existente. Os nomes abaixo documentam o contrato; não constituem
instrução para ativar flags indiscriminadamente.

| Variável | Local e finalidade |
|---|---|
| `NEXUS_V8_SESSION_BINDING_JSON` | Receiver, worker e bootstrap: mesmo objeto exato com `session_id`, `clinic_id`, `calendar_id`, `sender`, `phone_id` |
| `NEXUS_V8_SESSION_INGRESS_ENABLED=YES` | Receiver: habilita a rota da sessão após a adoção e conferência do binding |
| `NEXUS_V8_SESSION_WORKER_ENABLED=YES` | Worker privado: habilita o supervisor desta sessão |
| `NEXUS_V8_SESSION_SELF_REVIEW_APPROVED=YES` | Worker e bootstrap: opção explícita do teste solo com os dois papéis |
| `NEXUS_V8_SESSION_ADOPTION_APPROVED=YES` | Bootstrap: autoriza a única adoção da linhagem fixada; retirar após registrar seu resultado |
| `NEXUS_V6_PRIVATE_PILOT_APPROVED=YES` | Caminhos privados existentes de Calendar e STOP; permanece sujeito às verificações originais |
| `NEXUS_V6_PRIVATE_REFRESH_APPROVED=YES` | Somente quando o refresh privado já estiver autorizado; não altera o consentimento |
| `RENDER_SERVICE_ID` | Identidade efetiva do serviço, conferida pelo código; não substituir por atestado manual |

O `session_id` deve satisfazer o formato privado `v8s-...`. Os bindings de rota,
enrollment, sessão e calendário precisam coincidir. Não reutilizar os descritores
de retomada do helper anterior, revisões herdadas de política, flags para pular
abertura ou configuração estática de uma rodada antiga. O adapter gera a
configuração de cada epoch e usa a revisão recebida pelo provisionamento atual.

Dependências privadas existentes:

- Receiver: `NEXUS_V6_INGRESS_DATABASE_URL` com papel runtime restrito,
  `NEXUS_V6_META_APP_SECRET`, `NEXUS_V6_INGRESS_DIGEST_KEY_B64` e, para a verificação
  do callback, `NEXUS_V6_META_VERIFY_TOKEN`. Não precisa do DSN owner nem do token
  de envio para apenas enfileirar entradas.
- Worker: `NEXUS_CATALOG_DATABASE_URL` para as escritas protegidas;
  `NEXUS_V6_PRIVATE_DATABASE_URL` para o conector restrito V6; chaves Meta já
  existentes e `NEXUS_V6_META_ACCESS_TOKEN` para o transporte aprovado.
- Calendar: enrollment privado, chaves de cifra/índice e configuração OAuth já
  existentes (`NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON`,
  `NEXUS_GOOGLE_ENCRYPTION_KEY_B64`, `NEXUS_GOOGLE_INDEX_KEY_B64`,
  `NEXUS_GOOGLE_CLIENT_ID`, `NEXUS_GOOGLE_CLIENT_SECRET`).

O conector runtime aceita o grupo opcional **exato**: SELECT de `sessions`,
`inbox` e `outbox`, mais INSERT de `inbox`. Grupo incompleto ou privilégio
adicional é negado. `events`, `booking_claims` e `epochs` não recebem acesso
runtime. A aplicação das tabelas cabe ao owner; não existe DDL no import,
webhook, START ou supervisor, nem função SECURITY DEFINER nova.

Referências: [receiver](../scripts/v8_session_wsgi.py),
[roteador público](../scripts/v7_meta_host_wsgi.py),
[verificador de conexão](../nexus_integrado/nexus_adaptacao/v6_google_write_connection.py)
e [migração](../migrations/v8_durable_session.sql).

## Sequência de rollout

1. **Fechar o gate final.** Registrar o resultado do delta UTC, da composição PG,
   das permissões e da regressão; conferir o diff e fixar o SHA candidato. Os
   resultados anteriores não substituem esse registro.
2. **Publicar código compatível com V8 desativado.** Conferir o mesmo SHA nos
   serviços existentes, mantendo a rota/worker de sessão desligados. O conector
   atualizado aceita tanto a ausência quanto a presença do grupo opcional exato.
   Esta publicação precisa preceder a concessão das permissões novas; o conector
   antigo pode rejeitá-las.
3. **Aplicar a migração revisada com o owner.** Conferir identidade e banco
   operacional isolado antes da operação. Registrar reconhecimento de commit,
   existência das seis tabelas, triggers e ACLs. Não executar os testes
   destrutivos do banco descartável nesse banco.
4. **Revalidar a linhagem e preparar o binding privado.** Confirmar os dois runs
   fechados, zero operação incerta e validade restante do intake. Não mudar o
   horário original de confirmação nem reabrir um run para fazer a adoção passar.
5. **Executar o bootstrap uma vez no worker autorizado.** O entrypoint é
   `python -m scripts.v8_session_bootstrap`. Registrar o resultado categórico e
   reler a sessão/evento de adoção. `ADOPTED` cria a sessão; `ALREADY_ADOPTED`
   significa o mesmo registro existente. `COMMIT_UNKNOWN_NO_RETRY` requer
   reconciliação por leitura antes de qualquer nova ação. Remover a flag de
   adoção depois de registrar o desfecho.
6. **Ativar a rota e o supervisor com o mesmo binding.** O host mantém o callback
   existente `/webhooks/whatsapp/v6` e, com a flag V8, o encaminha para a aplicação
   `/webhooks/whatsapp/v8`. Conferir HTTPS, host esperado e identidade real do
   receiver. Iniciar uma instância privada de
   `python -m scripts.v8_session_worker`, com a autorização solo explícita.
7. **Observar a primeira entrada real.** Sem envelope recente autenticado, o
   estado esperado é `WAIT_USER_MESSAGE`. Uma mensagem nesta conversa do ChatGPT
   não é uma entrada do WhatsApp. Depois de uma entrada real válida, conferir o
   inbox, evento de processamento, oferta e recibos. O healthcheck apenas prova
   presença de código; não prova atendimento operacional.
8. **Acompanhar a sequência dos dois papéis.** Conferir seleção, confirmação,
   aprovação profissional, verificação fresca Calendar, claim único, resultado
   verificado e STOP. Atualizar este checkpoint apenas com evidência observada.

Não executar helper antigo de lançamento nem criar outro session_id para
contornar uma tentativa incerta ou uma adoção já registrada.

## Pausa, recuperação e rollback

Para conter novos trabalhos, parar a entrada/execução da sessão e solicitar a
parada normal do supervisor. As flags são lidas na configuração dos processos;
editar uma variável no painel, isoladamente, não é recibo de STOP. Preservar a
capacidade do caminho STOP original até verificar o encerramento do epoch com
sua configuração e sua revisão exatas. Conferir relay, lease, política CREATE e
resultado de encerramento antes de declarar o teste contido.

| Estado observado | Próximo passo permitido |
|---|---|
| Plano de mensagem `PLANNED`, ainda válido | Retomar pelo mesmo worker/chave; o claim reconfere contexto e janela |
| Mensagem `ACCEPTED` | Preservar o recibo e continuar a partir do estado atual; não reenviar para testar |
| `ATTEMPTED`, `UNKNOWN`, commit desconhecido ou epoch incompleto | Conter efeitos e reconciliar por leitura; nenhum retry automático |
| `NEEDS_REOFFER`, sessão ainda válida | Aguardar `RENEW` ou ação autorizada; consultar disponibilidade nova |
| `WAIT_DATABASE_RECONNECT` após falha de leitura/conexão | O supervisor pode reconectar; o ciclo seguinte relê journals antes de qualquer efeito |
| `ACCESS_RENEWAL_REQUIRED` | Recuperar acesso/consentimento pelo processo original, sem alterar seu vencimento |
| `HOLD` | Revisão privada com evidências; não apagar claims ou mudar a fase em SQL |
| `EXPIRED` | Encerrar esta sessão; a adoção e o prazo não são reiniciados |
| Booking verificado com STOP pendente | Preservar o booking e resolver o fechamento; não criar outro evento |

O rollback operacional preferencial desativa a rota e o supervisor V8 mantendo o
código que conhece as ACLs opcionais. Não apagar tabelas, inbox, recibos, eventos,
claims ou epochs; não zerar revisão/geração nem fazer `ATTEMPTED → PLANNED`.

Se for necessário voltar também ao binário anterior ao suporte de sessão, a
revisão de rollback precisa considerar o verificador de permissões: o grupo
novo pode ser rejeitado pelo conector antigo. Nesse caso, após conter receiver e
worker e conferir os efeitos pendentes, o owner deve retirar o grupo opcional
inteiro de permissões runtime e verificar a compatibilidade legada. Os dados e
as permissões legadas permanecem preservados. Não deixar um grupo parcial nem
ampliar privilégios para forçar a conexão.

## Testes e evidência para fechar o checkpoint

O harness PG aceita somente `current_database() = 'v7_disposable'` antes de DDL
ou TRUNCATE. Usa `NEXUS_V7_DISPOSABLE_TEST_DSN` para o owner e, quando configurado,
`NEXUS_V7_DISPOSABLE_RUNTIME_DSN` para as provas de receiver. A conexão runtime é
conferida antes de `SET ROLE`. Não imprimir esses valores. As suítes que truncam
o banco descartável devem executar em sequência, nunca em paralelo.

Casos relevantes abrangidos pelo gate final:

- [Store](../tests/test_v8_session_store.py): adoção e prazo original, linhagem,
  ausência de efeitos legados incertos, concorrência/CAS, imutabilidade, renovação,
  prazos separados, perda do reconhecimento de commit, claim global e ACLs.
- [Composição PG](../tests/test_v8_session_integration_pg.py): coordinator,
  protocolo e evidência reais sobre PostgreSQL; três ações assinadas; claim
  obrigatório; negação de prova adulterada; reinício sem reenviar. Meta e Calendar
  são portas sintéticas nesse teste.
- [Permissões de conexão](../tests/test_v8_resume_connection_permissions.py):
  grupo opcional ausente/exato aceito, 14 grupos parciais negados, 38 privilégios
  extras negados e restrições legadas preservadas. A execução local de 13 testes
  passou; trata-se de catálogo sintético, sem libpq, DDL ou conexão externa.
- [Protocolo](../tests/test_v8_session_protocol.py),
  [FSM](../tests/test_v8_session_flow.py),
  [worker](../tests/test_v8_session_worker.py),
  [evidência](../tests/test_v8_session_evidence.py),
  [Calendar](../tests/test_v8_session_calendar.py) e testes de receiver/legado
  selecionados para o gate.

A correção UTC preserva os dois formatos usados: estado com `+00:00` e protocolo
assinado com `Z` e seis casas decimais. O teste PG do delta usa envelope sintético
realmente assinado, janela derivada do evento, `build_message`, plano, claim e
recibo persistido; não reescreve os metadados assinados.

### Registro operacional observado

| Evidência | Valor neste checkpoint |
|---|---|
| SHA do código revisado/publicado e ativo | `94b572f6de4212dab66d85556929230009d575c0` |
| Gate PG e composição da base anterior | 261 testes, OK, exit 0, zero skips, 179,049 segundos; inclui 28 casos PG e 2 casos de composição |
| Lista e resultado da regressão final | Grupo final de 103 testes legados aprovado, dentro dos 261; preservar log sanitizado da execução |
| Deploy receiver | `dep-dbvnsnnf3r2c73eijpjg`, código `94b572f`, `live` em 19/11/2026 22:56:19.860028 UTC |
| Deploy worker | `dep-dbvnrs6k1f9s73fc45v0`, código `94b572f`, `live` em 19/11/2026 22:54:23.438354 UTC |
| Recibo de migração e ACLs | Migração aplicada uma vez; `connect_v6_write` aceitou a identidade e o grupo exato de permissões; leituras da sessão confirmadas |
| Sessão e adoção | `v8s-solo-20261119-a`, adoção única preservada; `BOOKED`, geração 1, revisão 10 na auditoria |
| Confirmação original e vencimento | `2026-11-19T13:06:19.867414+00:00` e `2026-11-20T13:06:19.867414+00:00` — vencimento em 20/11 às 10:06:19 em Brasília |
| Entrada real, ofertas e três provas por digest | 19 envelopes assinados conferidos; `SELECT`, `CONFIRM` e `APPROVE` distintos e historicamente válidos |
| Booking e epochs | Um booking `CONFIRMED`; epoch de booking `CLOSED/CONFIRMED`; dois epochs de refresh históricos `CLOSED`; uma confirmação final entregue |

A descrição atual é: **teste solo da Opção A concluído, com agendamento real de
teste, três ações explícitas, execução encerrada e confirmação final entregue**.
Esse resultado não representa a conclusão das funcionalidades de voz, briefing
ou de toda a V8. A sessão concluída conserva o comprovante; não deve ser
reiniciada para demonstrar status ou tentar a mesma reserva novamente.
