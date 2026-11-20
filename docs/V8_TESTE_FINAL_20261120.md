# NEXUS — preparação do teste final de texto

## Resultado atual

**Novo teste ativo e aguardando Lucas no WhatsApp.** A conferência final foi
realizada em **20/11/2026 às 08:50:34 de Brasília**. O atendimento novo está em
`WAIT_USER`, revisão 0, com respostas vazias, nenhuma entrada recebida e nenhuma
mensagem enviada. O teste completo com uma nova reserva ainda não aconteceu.

| Verificação | Resultado confirmado |
| --- | --- |
| Testes locais selecionados | 230 aprovados |
| PostgreSQL descartável real | 7 testes de intake e 4 de renovação aprovados |
| Receptor | Ativo às 08:47:17 de Brasília |
| Worker | Ativo às 08:48:15; aguardando nova mensagem |
| Imagem original da NIA | Metadados reais verificados; exigida em cada resposta do novo fluxo |
| Google Calendar | Acesso real verificado e três horários livres na consulta de prontidão |
| Atendimento anterior | `BOOKED`, com a prova anterior preservada |
| Nova rodada | `v8s-solo-20261120-b`, independente e vazia |
| Escritas na agenda | Flags fechadas; nenhum novo agendamento criado |
| Locks e intents OAuth pendentes | Zero |

Para começar, Lucas deve enviar **agendar** na conversa **Test Number Nexus**.
As escolhas devem ser feitas pelos botões novos. O percurso inclui questionário,
confirmação do resumo, escolha de horário, confirmação do paciente e aprovação
no papel **Profissional — teste**. A aparição da imagem em cada resposta, o novo
evento na agenda e a entrega da confirmação final precisam ser verificados
nessa execução real.

Esta rodada permanece limitada à linha solo e à agenda **NEXUS — Testes**.
O uso com pacientes reais depende da validação acima e da configuração
definitiva da operação. Voz, cancelamento/remarcação após a reserva e briefing
T−10 não foram liberados nesta entrega.

Evidência estruturada: `docs/evidence/v8_final_preparation_20261120.json`.
Captura da conferência: `docs/evidence/nexus_teste_final_20261120.jpg`.

## Pedido e limite da rodada

Lucas pediu para finalizar um novo teste, deixar o programa pronto para uso real
e tratar esta rodada como a validação final antes do aplicativo real. A autorização
vigente permite implementar, testar e publicar na infraestrutura existente.

Esta entrega prepara **um novo atendimento independente**, no mesmo número solo,
com a mesma imagem original da NIA e a agenda isolada **NEXUS — Testes**. A liberação
para pacientes reais, outra clínica, outra linha ou outro profissional não é
inferida dessa configuração de teste. Nenhum novo serviço pago é criado.

## Mudança implementada

- Novo intake vazio, com identidade e prazo próprios, iniciado por mensagem real
  assinada do WhatsApp. Nenhuma resposta ou aprovação anterior é copiada.
- Perguntas, revisões e resumo final usam botões `NXS8I` e a imagem original.
  O teste informa explicitamente que o atendimento desta rodada será por texto.
- Cada ação exige o recibo aceito do prompt exato, contexto do WhatsApp, vínculo,
  revisão, etapa, HMAC e validade. Mensagens comuns não confirmam escolhas.
- Avisos de entrega, texto sem ação e botões antigos são consumidos sem alterar
  a revisão do prompt ainda aberto. Um reinício não repete mensagens aceitas.
- Tentativas sem resultado conhecido permanecem bloqueadas para reconciliação;
  não há reenvio automático de uma mensagem incerta.
- A promoção para a sessão de agenda revalida os envelopes, recibos e transições
  do intake. Só ocorre após confirmação real do resumo final.
- A sessão nova começa em `NEEDS_OFFER`, sem horários, seleção, confirmações ou
  reserva anteriores. Continua pelo coordenador V8 já existente.
- A reserva continua exigindo três eventos novos e distintos: seleção do horário,
  confirmação do paciente e aprovação no papel **Profissional — teste**.
- Callbacks atrasados permanecem associados ao atendimento que enviou a mensagem.
- A extensão de banco preserva a origem legada e registra a nova origem
  `FRESH_INTAKE` sem modificar o agendamento concluído.

## Autoridade e implantação

A nova execução depende de `NEXUS_V8_FRESH_INTAKE_ENABLED=YES` no worker e no
receptor, de uma preparação explícita e da identidade exata já autorizada.
Publicar o código com a opção ausente mantém o comportamento anterior.

O receptor continua podendo ler os estados/recibos e inserir apenas os envelopes
brutos. Não ganha permissão para avançar etapas, enviar mensagens, emitir
consentimento administrativo ou criar reservas.

A renovação administrativa usa um plano limitado a 24 horas, ligado à revisão,
validade e conteúdo cifrado reais da política V6. O pedido humano atual e a
revisão técnica do agente são registrados separadamente. A revisão técnica não
é apresentada como outra aprovação humana. O procedimento altera somente a
validade, exige CAS e grava auditoria imutável na mesma transação. Não altera
tokens OAuth, credenciais, destinatários, escopos ou os sinalizadores fechados de
CREATE/refresh/cancel/reschedule. As janelas curtas originais continuam exigidas
para efeitos na agenda.

## Evidência anterior à implantação

Leitura somente em 20/11/2026 às 08:20:11 de Brasília
(`2026-11-20T11:20:11.756481Z`):

- Código em execução: `bfab8468fa2615976a70b9ea175cb40872a02731`.
- Nova opção de intake: desativada.
- Sessão anterior: `v8s-solo-20261119-a`, `BOOKED`, revisão 12.
- Oito mensagens anteriores aceitas.
- Hash da prova anterior, incluindo estado e reserva:
  `3bbd294e268da998c44f1db0b9fb1429bae4414a3e1e60dbdbebd1ab8d4180b9`.
- Política: revisão 84, validade encerrada em
  `2026-11-20T00:58:25.917634Z`, todos os efeitos fechados,
  sem pausa e sem revogação.
- Essa leitura não gravou dados e não fez chamadas a Meta ou Google.

## Validação local desta alteração

213 testes locais passaram na bateria que reúne protocolo, coordenador, ingresso,
transporte, ACL, renovação administrativa e regressões do fluxo V8 existente.
Mais 17 testes puros e com portas simuladas do novo armazenamento passaram.
Total dessa seleção: **230 testes locais aprovados**.

Um caso integrado percorre o intake completo e, após a promoção, executa
SELECT → CONFIRM → APPROVE pelo coordenador de agenda real com provedores
simulados. Termina `BOOKED` uma única vez, inclusive após clique duplicado e
reconstrução dos coordenadores. Isso é validação de código, não um envio real.

Sete casos de PostgreSQL do intake e quatro da renovação estão preparados para
o banco descartável já existente `v7_disposable`. Eles devem rodar em processos
separados, com conferência das identidades owner/runtime antes dos fixtures.
No primeiro checkpoint, ainda não tinham sido executados no ambiente remoto.

### Primeira execução remota

Código `0a7fd79baa2019dc55514e5ce693940d43569739` publicado com a nova opção
desativada nos dois serviços. Worker ativo às 08:25:06 de Brasília; receptor
ativo às 08:25:19. A execução anterior continuou `BOOKED`.

Os sete testes de intake no PostgreSQL descartável passaram, sem skips, em
117,273 segundos. Foram usadas conexões distintas e verificadas de owner e
runtime; nenhum fixture apontou para o banco operacional.

A primeira bateria de renovação teve três testes aprovados e uma falha no
fixture de conexão restrita. O fixture tentava executar `SET ROLE` a partir
do owner, que corretamente não tem essa associação no ambiente. A verificação
separada confirmou `InsufficientPrivilege`, SQLSTATE `42501`, enquanto a conexão
runtime real podia selecionar seu próprio papel. Nenhuma permissão foi ampliada.
O teste foi corrigido para usar a conexão runtime independente já fornecida.
O ajuste de fixture, revisão `f6be`, estava ativo no worker em
`2026-11-20T11:32:58Z` (08:32:58 de Brasília). A nova execução dos quatro testes
de renovação passou integralmente em **19,171 segundos**, usando a conexão
runtime independente real. Com isso, as baterias remotas confirmadas são
**7/7 para intake** e **4/4 para renovação**.

## Checkpoint operacional confirmado

A migração no banco operacional retornou `MIGRATIONS_COMMIT_ACK`. A prova da
sessão anterior permaneceu exatamente
`3bbd294e268da998c44f1db0b9fb1429bae4414a3e1e60dbdbebd1ab8d4180b9`.
Na conferência dessa migração havia **zero intakes novos e zero registros de
concessão administrativa**; o histórico anterior foi preservado.

A conferência com a conexão runtime real confirmou os limites de acesso:

- Sem `USAGE` no schema da renovação administrativa.
- `INSERT` permitido no inbox do novo intake.
- `UPDATE` negado nos estados do intake.

A renovação administrativa limitada foi preparada às
`2026-11-20T11:40:13.758206Z` (08:40:13 de Brasília), com estes identificadores:

- Pedido: `nexus-chat-new-test-20261120`.
- Plano: `fa33f0b6fc3f8db3a25c2b09a4cb270f0698258d405fdba5e40d1bca2c4acf4e`.

O owner registrou o pedido humano atual e, separadamente, a revisão técnica do
agente. A aplicação retornou `RENEWAL_COMMIT_ACK`, levou a política à
**revisão 85** e foi reconferida como `APPLIED_VERIFIED`. A nova validade termina
em **21/11/2026 às 11:07:39 UTC**, equivalentes a **08:07:39 de Brasília**.
Essa operação administrativa fez **zero chamadas a provedores** e não abriu,
por si só, as janelas de efeito na agenda.

Até este checkpoint, nenhum novo intake foi preparado ou iniciado. A verificação
efetiva de prontidão de Meta e Calendar ainda está em andamento, e as respostas
reais do novo atendimento continuam pendentes. Os resultados acima comprovam
testes, migração, limites de acesso e renovação; **não comprovam um novo fluxo
completo no WhatsApp nem um novo agendamento real concluído**.

## Prontidão observada e preparação do novo intake

Na verificação real de Meta em `2026-11-20T11:41:46.967644Z`, a linha exata
retornou verificação positiva. Os metadados confirmaram a imagem original de SHA
`b3ed3012891ccb0f6c926a961a4b53139818826a1f086ae73deeb2e925a2a1b1`,
com validade até `2026-12-16T18:45:45.754534Z`.

A credencial Google encontrada estava vencida desde
`2026-11-19T21:37:48Z`. Duas tentativas de adquirir o advisory lock foram
recusadas imediatamente, antes de qualquer claim ou chamada a provedor.
A alternativa aplicada foi uma espera limitada a cinco segundos na **mesma
chave de exclusão**, que permitiu adquirir o lock. O mecanismo original executou
uma única renovação, iniciada em `2026-11-20T11:45:18.505814Z` e encerrada em
`2026-11-20T11:45:21.949849Z` com `V6_REFRESH_STORED_VERIFIED_NO_CREATE`.

O GET real de Calendar registrado em `2026-11-20T11:45:21.138705Z` retornou
`AVAILABLE`, com três opções observadas para 20/11: **13:00, 13:30 e 14:00 UTC**
(10:00, 10:30 e 11:00 de Brasília). A credencial renovada expira em
`2026-11-20T12:45:18.810389Z`. Esses horários são resultado daquela leitura,
não reservas nem promessa de disponibilidade em uma escolha posterior.

A leitura posterior confirmou a política na **revisão 87**, todos os efeitos
fechados, nenhum lock OAuth pendente e nenhum efeito incerto. A prova do
agendamento anterior continuou exatamente
`3bbd294e268da998c44f1db0b9fb1429bae4414a3e1e60dbdbebd1ab8d4180b9`.

O novo intake **`v8s-solo-20261120-b`** foi preparado com resultado `PREPARED`
em `2026-11-20T11:45:56.652214Z`, com validade até
`2026-11-21T11:07:39Z`. A conferência encontrou `WAIT_USER`, revisão **0**,
estado inicial exato e respostas vazias. Não havia entradas no inbox, mensagens
no outbox ou sessão de agenda promovida. Para esse novo atendimento, permaneciam
**zero mensagens enviadas e zero novas reservas**.

A atualização do vínculo do receptor e de `NEXUS_V8_FRESH_INTAKE_ENABLED=YES`
disparou o deploy **`dep-dc03667lk1mc73c8t4b0`** em
`2026-11-20T11:46:32Z`. O receptor ficou **ativo em
`2026-11-20T11:47:17.728668Z`**. Depois, a atualização conjunta do vínculo e da
mesma flag no worker disparou **`dep-dc036n740ujc73f97io0`**, que ficou **ativo
em `2026-11-20T11:48:15.814743Z`**. Ambos executam
`f6be6a04e6bcce5a8b2479b1775ca2532228de08`.

A nova instância `djjwt` registrou `V8_SESSION_INTAKE_WAIT_USER_MESSAGE` às
`2026-11-20T11:48:18.961042429Z`. A anterior `kxnn2` encerrou normalmente às
`2026-11-20T11:50:16.359355399Z`; a nova continuou aguardando mensagem às
`2026-11-20T11:50:21.463692269Z`.

O readback na instância nova às `2026-11-20T11:50:34.659557Z` confirmou o
commit exato, o novo vínculo e as quatro flags operacionais necessárias.
O novo intake continuava `WAIT_USER`, revisão 0, sem respostas, inbox, outbox ou
sessão de agenda promovida. A sessão anterior permanecia `BOOKED` com a mesma
prova; a política permanecia na revisão 87, com todos os efeitos fechados,
sem locks ou intents OAuth. O próximo passo é a mensagem real de Lucas.

## Critério de conclusão operacional

A rodada só estará concluída após os testes de banco, implantação verificada,
preparação do intake e renovação legítima da agenda, seguidos das respostas reais
de Lucas no WhatsApp. É necessário comprovar a imagem nas mensagens, os três
eventos novos de agendamento, o evento correto no Calendar, o fechamento das
janelas de escrita e a entrega da confirmação final.

Voz, cancelamento/remarcação depois da reserva e briefing automático T−10 não
integram esta entrega de texto e não podem ser anunciados como liberados.
