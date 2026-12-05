# Spec: limitação de taxa e proteção contra abuso no ingresso V8 (#350)

- Status: rascunho
- Aprovada por / data:

## Contexto
O receptor público (`srv-dbt3p661egvs73fb8q7g`, gunicorn com 1 worker e 2 threads, 1 instância) aceita `POST /webhooks/whatsapp/v8`. Hoje `V8SessionApplication.__call__` valida método, TLS, Host, formato, tamanho (≤ 32768) e formato da assinatura, mas **chama `self.factory()` antes de saber se a assinatura HMAC é válida**. `factory()` lê o env e monta os stores, mas a conexão com o banco é preguiçosa: `inspect_incoming` e `verified_sender` conferem a assinatura antes de qualquer SQL. Por isso uma assinatura falsa hoje **não** chega ao banco. Mesmo assim, cada POST falso refaz a montagem dos objetos. Se o env estiver quebrado, essa montagem responde 503 em vez de 403 (o ensaio 4a reproduziu isso). E cada requisição gera uma linha de log, sem teto. Não há limitador explícito de taxa no código. Não se afirma nada sobre proteções da Render ou de algum proxy na frente: isso fica NÃO TESTADO.

## Comportamento esperado
Tudo fica atrás de `NEXUS_V8_INGRESS_GUARD_ENABLED=YES`. Com a flag desligada (padrão), o comportamento é **idêntico ao atual, byte a byte**.

Com a flag ligada:
1. **G1, assinatura antes da montagem.** O HMAC-SHA256 de `X-Hub-Signature-256` é conferido sobre os bytes originais, com o app secret, **antes** de `factory()`. Se a assinatura for inválida, a resposta é sempre `403 DENIED`, com 0 chamadas a `factory()`. O worker continua reverificando tudo depois de tirar da fila (não muda).
2. **G2, log sem enxurrada.** As rejeições de formato e assinatura são contadas numa janela de 60 s. As primeiras 10 da janela geram o log normal. As seguintes não geram linha. Quando a janela vira, sai uma única linha `V8_INGRESS_GUARD_SUPPRESSED_<N>` (só o número, sem conteúdo). A resposta HTTP não muda: continua 403.
3. **G3, replay de evento já gravado.** Depois de um resultado `ENQUEUED` ou `ALREADY_ENQUEUED`, o SHA-256 dos bytes brutos fica em memória (no máximo 4096 itens, 15 min). Um POST idêntico e assinado dentro desse prazo responde `200 EVENT_COMMITTED` sem chamar `factory()`. Só entra no cache o que já foi gravado de forma durável, então um retry da Meta nunca se perde. Esse resultado tem log próprio, `V8_INGRESS_REPLAY_CACHED`.
4. **G4, volume por remetente autenticado.** Mensagens de paciente (não STATUS) com assinatura válida passam por um balde de fichas por remetente: 30 de rajada e reposição de 30 por minuto. O remetente é identificado por um HMAC do número feito com a chave de digest; o número nunca fica guardado. Quando o balde esvazia, a resposta é `503 NOT_COMMITTED` com `Retry-After: 60`, nada é gravado e a Meta tenta de novo depois, então nada se perde. Os STATUS (recibos da Meta) usam um balde global à parte: 600 de rajada e 600 por minuto. O log é `V8_INGRESS_RATE_LIMITED_SENDER` ou `V8_INGRESS_RATE_LIMITED_STATUS`.
5. O estado fica todo em memória, protegido por lock (2 threads). Um reinício zera os contadores, o que é aceitável: o pior caso é voltar ao comportamento de hoje.

## Fora de escopo (o que NÃO pode mudar)
- Os fluxos já provados: BOOKED de 19/11 e 02/12. As janelas, as flags de segurança e o uso exclusivo de dados fictícios.
- A verificação GET (challenge), a ordem e os códigos de resposta com a flag desligada, e a reverificação no worker.
- Limitação por IP. Atrás da Render, o IP real vem de cabeçalho que pode ser forjado, então não serve como identidade.
- Teste de ataque em produção. Ligar a flag em produção também fica de fora: exige autorização do Lucas.

## Riscos
- **Meta desativar o webhook por erros persistentes.** Só existe se G4 disparar por muito tempo. Com os limites acima, isso exigiria mais de 30 mensagens por minuto do mesmo paciente. Mitigação: limites ajustáveis por env e a flag desligável.
- **G3 responder 200 a um evento que não foi gravado.** Impossível por construção: só entra no cache depois do status durável. Há teste para isso.
- **Lock virar gargalo.** As seções protegidas são O(1). Há teste com 2 threads.

## Critérios de aceite
- [ ] A1: com a flag desligada, a sequência de respostas e de chamadas a `factory()` é idêntica à de hoje nos testes existentes de `tests/test_v8_session_wsgi.py`.
- [ ] A2: com a flag ligada, 500 POSTs com assinatura inválida geram 500 respostas 403 e 0 chamadas a `factory()`.
- [ ] A3: com a flag ligada, uma enxurrada de 500 inválidos gera no máximo 10 linhas de rejeição mais 1 linha de resumo por janela.
- [ ] A4: um replay idêntico e válido, depois de ENQUEUED, recebe 200 sem chamar `factory()`. Depois de `NOT_COMMITTED` ou de erro, o replay chama `factory()` de novo (não fica em cache).
- [ ] A5: a 31ª mensagem do mesmo remetente no mesmo minuto recebe 503 com `Retry-After`, sem gravar. Outro remetente continua passando. Depois de 60 s (relógio falso), o primeiro remetente volta a passar.
- [ ] A6: STATUS não consome o balde do remetente, e o balde global de STATUS funciona.
- [ ] A7: 2 threads concorrentes com 200 replays não fazem nenhuma gravação duplicada nem lançam exceção.
- [ ] A8: os logs contêm só códigos fixos, sem número, corpo ou assinatura.
- [ ] A9: `tests/test_v8_state_contract.py` continua passando.

## Plano de teste
Teste novo `tests/test_v8_ingress_guard.py`, só com fakes (sem rede e sem banco), relógio injetável e captura de stdout. Rodar também `tests/test_v8_session_wsgi.py` e `tests/test_v8_state_contract.py`. Ensaio 4a: subir o gunicorn local com a flag ligada e mandar uma rajada de POSTs inválidos e válidos assinados com secret descartável.

## Plano de rollback
Desligar `NEXUS_V8_INGRESS_GUARD_ENABLED`, que é o padrão. Se ainda assim precisar, redeploy do SHA anterior.
