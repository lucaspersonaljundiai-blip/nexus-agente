# Spec: Catálogo de procedimentos (NIA explica antes de agendar)

- Status: rascunho
- Aprovada por / data: aguardando o Lucas

## Contexto
Hoje a NIA só conduz uma triagem fixa (botões: modo, motivo, atendimento, exames) pensada para odontologia, e só entende texto livre depois da consulta marcada (cancelar, remarcar, status). Uma clínica de estética tem muitos procedimentos, e a pessoa quer entender o que é cada um **antes** de agendar. Hoje isso não existe: Informação não mapeada no grafo atual.

## Comportamento esperado
1. A clínica tem um **catálogo** de procedimentos cadastrado (não escrito pela NIA). Cada item: nome, nomes populares, categoria, explicação em linguagem leiga, como é feito (passos simples), duração, número de sessões típico, preparo, cuidados depois, quem NÃO deve fazer (avisos), observações, faixa de preço (opcional), exige avaliação prévia (sim/não).
2. Em qualquer momento antes de agendar, a pessoa pode perguntar ("o que é peeling?", "quais procedimentos vocês fazem?", "dói?", "quanto dura?"). A NIA responde **só com o que está no catálogo**, em português claro para leigo, curto, uma ideia por mensagem.
3. Se a informação pedida não está cadastrada (por exemplo preço sem faixa), a NIA diz que não tem essa informação e oferece falar com a clínica. Nunca inventa.
4. A NIA não dá conselho médico, não diagnostica, não promete resultado, não diz que um procedimento "serve" para a pessoa. Para "qual é o melhor pra mim?", explica as opções do catálogo e indica avaliação com o profissional.
5. Depois de entender, a pessoa toca em **"Quero agendar este"**. O procedimento escolhido entra no atendimento (substitui a pergunta de motivo) e a **duração do catálogo define o tamanho do horário** oferecido.
6. Procedimentos que exigem avaliação prévia só oferecem horário de **avaliação**, com **duração própria de avaliação** cadastrada no catálogo (campo obrigatório quando "exige avaliação" = sim; sem ele o procedimento não é oferecido para agendar).
6a. **Duração única de ponta a ponta.** Hoje o protocolo de sessão (`v8_session_protocol.py`, linha 381) e o adaptador de calendário (`v8_session_calendar.py`, linha 76) exigem exatamente 30 minutos. A mudança troca essa constante por uma **duração efetiva** gravada no atendimento no momento da escolha (`duration_minutes`, inteiro, múltiplo de 5, limites definidos no catálogo). Oferta, confirmação, bloqueio provisório e evento no Google Calendar usam **o mesmo intervalo**; qualquer divergência é recusada antes de gravar (nunca oferecer algo que a confirmação recusaria).
6b. **Sem catálogo ou sem duração escolhida, vale 30 minutos** (comportamento atual preservado).
7. Cada pessoa tem seu atendimento isolado (modo multi-paciente); o que uma consulta não aparece para outra.
8. Texto livre continua sem aprovar nem selecionar nada sozinho: a escolha do procedimento e do horário exige toque de confirmação.

## Desenho (nós e arestas novos no grafo)
- Nó **Catálogo de procedimentos** (tabela por clínica, só leitura para a NIA) → alimenta **Explicação ao leigo** → leva a **Escolha de procedimento** → define **Duração do horário** → **Agendamento V8** (Google Calendar).
- Nó **Intenção "quero saber de procedimento"** no texto livre (hoje só existe pós-agendamento). Entende nome com ou sem acento, sinônimos e apelidos do catálogo, e listas ("o que vocês fazem?").
- Nó **Limites de linguagem** (não prometer, não diagnosticar), aplicado a toda resposta do catálogo.
- Cadastro: o Lucas fornece os procedimentos; eu carrego no banco **de teste**, com dados fictícios até ele mandar.

## Fora de escopo (o que NÃO pode mudar)
- Fluxos já provados: BOOKED 19/11 e 02/12; janelas e flags de segurança; escrita externa só com autorização válida.
- Sem dados de pacientes reais, sem gasto novo, sem V9, sem abertura de rede do banco, sem ampliar privilégio do receptor.
- Preço, indicação clínica e contraindicação só aparecem se o Lucas cadastrar e, para estética real, depois de revisão do profissional responsável.
- O papel do receptor continua só inserindo; o catálogo é lido pelo worker (papel dono), nunca pelo receptor.

## Rollback com ofertas abertas e reservas em andamento (decisão de desenho)
- O atendimento grava `duration_minutes` junto com a oferta (coluna aditiva, padrão 30). A versão anterior só entende 30 minutos.
- **Chave de suspensão** (`NEXUS_V8_VARIABLE_DURATION`, padrão desligada): desligada, toda oferta nova usa 30 minutos. É a primeira ação de qualquer rollback e não exige redeploy.
- **Ordem do rollback, nunca fora dela:**
  1. Desligar a chave: nenhuma oferta nova com duração diferente de 30.
  2. Expirar as ofertas abertas com duração diferente de 30 (`OFFER_EXPIRED`; a pessoa recebe "o horário mudou, escolha de novo").
  3. **Esvaziar as reservas variáveis em andamento**: sessões em APPROVED ou BOOKING com duração diferente de 30 seguem pelo caminho atual até BOOKED ou HOLD. BOOKING com efeito no Calendar de resultado incerto continua pelo fluxo de reconciliação existente (consulta o evento pelo identificador; nunca recria, nunca descarta) e termina em BOOKED ou HOLD para revisão do profissional.
  4. Verificação objetiva antes do redeploy: contagem de sessões com duração diferente de 30 nos estados APPROVED, BOOKING e ofertas abertas deve ser **zero**; se não for, o rollback de código não prossegue.
  5. Só então o redeploy do SHA anterior. **Reservas variáveis já confirmadas (BOOKED) bloqueiam o rollback de código.** A versão anterior não consegue cancelar nem remarcar um BOOKED com duração diferente de 30 minutos: a prova de origem (`v8_booking_origin._epoch()` via `SoloPilotConfig.parse()`) rejeita intervalos diferentes de 30. Escolha de desenho: **o rollback de código fica bloqueado enquanto existir BOOKED variável futuro**; a verificação do passo 4 passa a contar também BOOKED variável com início futuro. Alternativas: esperar o horário passar ou o paciente cancelar pela versão nova, ou fazer rollback para uma versão que já aceite duração variável. Não há rollback de código "parcial".
- A versão nova, ao subir sobre ofertas de 30 minutos antigas, as trata normalmente.
- Migração aditiva, sem remover nada, para o rollback do código não exigir rollback do banco.

## Riscos
- **Linguagem clínica:** explicação errada ou promessa de resultado. Mitigação: só texto cadastrado, aviso fixo, revisão do profissional antes de uso real.
- **Conflito com a triagem odontológica:** a pergunta de motivo hoje é fixa. Mitigação: catálogo por clínica; sem catálogo, fluxo atual intacto.
- **Duração × protocolo e calendário:** as duas validações fixas de 30 minutos precisam virar a duração efetiva ao mesmo tempo (mudança atômica no mesmo PR), senão uma oferta é aceita e depois recusada.
- **Duração × agenda:** horários de durações diferentes podem bater com compromissos existentes. Mitigação: ocupação calculada pela duração do catálogo, teste de borda.
- **Mensagens longas no WhatsApp:** explicação dividida em partes curtas, com botão "Quero agendar este" / "Ver outro".
- **Cobertura de teste:** o TLA+ só cobre o modelo; o ensaio ponta a ponta precisa ganhar o caso do catálogo.

## Critérios de aceite
- [ ] Sem catálogo cadastrado, o fluxo atual não muda (teste de regressão).
- [ ] "Quais procedimentos vocês fazem?" lista só itens ativos do catálogo.
- [ ] Pergunta sobre procedimento cadastrado devolve apenas campos cadastrados, em partes curtas.
- [ ] Campo não cadastrado (ex.: preço) gera "não tenho essa informação", nunca um valor.
- [ ] "Qual é o melhor pra mim?" não recomenda; indica avaliação.
- [ ] Texto livre nunca seleciona procedimento nem horário sem toque de confirmação.
- [ ] Escolher procedimento define a duração do horário oferecido; procedimento com avaliação prévia só oferece avaliação, com a duração de avaliação própria.
- [ ] Ponta a ponta com procedimento de duração diferente de 30 minutos: oferta, confirmação e evento no Calendar com o mesmo intervalo; divergência é recusada antes de gravar.
- [ ] Procedimento que exige avaliação, com duração própria, ponta a ponta.
- [ ] Rollback com oferta variável aberta: o passo de expiração a encerra; a versão antiga nunca confirma intervalo diferente de 30 minutos.
- [ ] Rollback com sessão variável em BOOKING e efeito no Calendar de resultado incerto: a reconciliação conclui em BOOKED ou HOLD sem criar evento duplicado; a verificação de contagem zero bloqueia o redeploy enquanto houver pendência.
- [ ] Com a chave desligada, nenhuma oferta nova sai com duração diferente de 30.
- [ ] Reserva variável já confirmada (BOOKED): cancelar e remarcar funcionam na versão nova (prova de origem com o intervalo gravado) e o teste de rollback prova que a verificação bloqueia o redeploy enquanto ela existir.
- [ ] Dois números diferentes não veem o procedimento/consulta um do outro.
- [ ] O receptor continua sem conseguir ler o catálogo (teste com o papel restrito).
- [ ] TLA+: invariantes "nenhuma resposta fora do catálogo" e "horário nunca com duração diferente da escolhida"; sem contraexemplo no modelo.
- [ ] Ensaio ponta a ponta inclui: pergunta, explicação, escolha, horário, confirmação.

## Plano de teste
Testes unitários do entendimento de intenção e da montagem das respostas; testes PostgreSQL descartáveis com o papel restrito; extensão do TLA+ e do ensaio; catálogo fictício de estética (limpeza de pele, peeling, depilação a laser, toxina, preenchimento etc.) só nos testes.

## Plano de rollback
Redeploy do SHA anterior; catálogo vazio desliga a função; flags voltam ao padrão desligado.

## Decisões pendentes do Lucas
1. Os procedimentos detalhados (ele disse que vai mandar). Até lá, só catálogo fictício de teste.
2. Quem revisa o texto clínico antes de uso real.
3. Se preço pode aparecer (faixa) ou sempre "falar com a clínica".
4. Migração da tabela do catálogo: só o Lucas aplica, com o papel dono.
