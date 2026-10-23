# Candidato de operações Calendar — revisão e integração pendentes

Data: 23/10/2026. Base remota imutável: PR #63,
`375509458ae1abe1608c347ac843ee47a71cbf04`.
Reserva anterior às alterações: issue #46, comentário 6367345555.

O código disponível para agendamento externo tinha uma lacuna concreta: o
`CalendarSaga` aceita exclusivamente `SQLiteMockCalendar` e o
`google_clinic_reader` só admite escopo de leitura. Este candidato acrescenta
o contrato de chamadas de criação, remarcação e cancelamento sem modificar
esses componentes, a branch da Skynet, OAuth, recibos ou servidor publicado.

## Entrega

- `nexus_integrado/nexus_adaptacao/calendar_write_candidate.py`:
  implementação independente com transporte e relógio obrigatoriamente injetados.
  Não importa cliente de rede, não carrega variáveis de ambiente, não abre banco
  e não possui endpoint, token, credencial ou configuração de ativação.
- `nexus_integrado/tests/test_calendar_write_candidate.py`:
  provedor em memória e testes offline, com sockets bloqueados.
- Este documento: contrato para integração e limites do resultado.

O evento possui ID estável derivado de clínica, agenda e reserva. Cada operação
possui fingerprint separado, derivado também da unidade, profissional, intervalo,
ID da operação e ETag anterior. Isso permite reconhecer uma resposta recuperada
sem aceitar outro evento ou outra alteração como a mesma operação. Não constitui
garantia distribuída de exactly-once.

O candidato usa somente agenda explicitamente vinculada a clínica/profissional/
unidade. Recusa aliases como `primary`, escopo readonly, grant desabilitado,
credencial vencida, intervalos sem fuso e alterações sem versão exata.
`TestCalendarGrant.enabled` é falso por padrão. Seus campos são declarações do
runtime confiável, não prova de consentimento ou autenticação do usuário.

Criação envia título fixo `NEXUS - TESTE FICTICIO`, horário opaco, sem convidados
e `sendUpdates=none`. Remarcação usa PATCH e cancelamento DELETE com `If-Match`.
Não altera eventos com convidados, convidados omitidos, recorrência, título fora
do fixture, tipo especial ou transparência que não bloqueie o horário. Cancelar
exige também correspondência do intervalo atual; a ETag isolada não basta.

## Resultados e retomada

| Estado | Significado limitado | Ação do runtime |
|---|---|---|
| `applied` | Resposta de transporte conferida, ou GET reconciliou a mesma operação | Persistir recibo/estado antes de comunicar sucesso |
| `conflict` | Evento, intervalo, versão ou fingerprint divergem | Revisão/reconsulta; não sobrescrever nem repetir automaticamente |
| `rejected` | Guarda local ou resposta explícita do provedor rejeitou a tentativa | Corrigir pré-condição e obter nova decisão autorizada |
| `unknown` | Resultado insuficiente para afirmar aplicação | Reter reserva/bloqueio e reconciliar; não confirmar ao paciente |

`attempt()` faz no máximo uma mutação por chamada. Pode executar GET antes e
depois. Em timeout, 409/412 ou resposta de sucesso malformada, busca o mesmo ID;
não gera um novo ID nem repete a escrita dentro da chamada. `reconcile()` executa
apenas GET e jamais transforma 404 em nova tentativa.

Uma confirmação DELETE perdida continua `unknown`, mesmo quando o GET retorna
404. Ausência não identifica quem removeu o evento nem exclui perda de permissão.
O candidato exige resposta 204 vazia para reconhecer o cancelamento diretamente.

## Integração exigida antes de qualquer piloto real

1. Skynet revisa este candidato e decide sua incorporação; não houve merge.
2. OAuth/sessão: obter identidade humana e grant real de escrita, confirmar
   clínica, profissional, unidade e uma agenda exclusiva de testes. O grant
   readonly do PR #63 NÃO deve ser promovido para escrita por alteração de flag.
3. Runtime: fornecer transporte autenticado com timeout real, TLS verificado,
   origem fixa, sem redirecionamento e sem retries automáticos de mutações.
   `timeout_seconds=10` no request é contrato a ser cumprido pelo transporte;
   este módulo não impõe um prazo a uma função Python arbitrária.
4. PostgreSQL: criar e reclamar atomicamente um intent durável antes de chamar
   `attempt`, preservando fingerprint, ID do evento, ETag e resultado entre
   processos/reinícios. Somente um executor pode possuir a tentativa. Após
   resultado desconhecido ou perda de processo, executar `reconcile` e manter
   o estado bloqueado até obter evidência suficiente. Esta entrega NÃO contém
   esse journal e NÃO deve ser chamada diretamente por webhook.
5. Agendamento: manter bloqueio de clínica/profissional/intervalo durante a
   verificação de disponibilidade, confirmação explícita e tentativa. A função
   `prewrite_check` precisa verificar também intenção durável, autorização e
   confirmação. Seu retorno booleano, por si só, não implementa nada disso.
   ID de evento/ETag não bloqueia reservas diferentes no mesmo horário. Não há
   atomicidade entre um free/busy Google e insert, nem proteção total contra
   edições externas; definir controle operacional e reconciliação.
6. Persistir o resultado antes de compor mensagem WhatsApp. Ligar aceite/recibo
   ao pipeline separado de recibos; `applied` não prova commit PG, envio ou
   entrega de mensagem. Falha no commit exige recuperação, sem reenvio cego.
7. Só depois: teste autorizado em calendário dedicado e WhatsApp de piloto,
   com prova de evento único, remarcação, cancelamento e recibo correlacionado.

Nada nesta entrega concede aprovação do piloto, configura Google/Render ou
substitui a autenticação, a agenda real ou a evidência do provedor.

## Verificação efetivamente executada

Python 3.12.14, cópia isolada, sem dependências externas:

```bash
cd nexus_integrado
PYTHONPATH=. python -m unittest discover -s tests -p test_calendar_write_candidate.py
python -m py_compile nexus_adaptacao/calendar_write_candidate.py tests/test_calendar_write_candidate.py
```

Resultado final: **35 testes PASS; zero falhas, erros e skips**; compilação PASS.
Os testes incluem o ciclo criar/remarcar/cancelar, replay em outra instância do
adapter, corrida simulada de criação 409, edição concorrente simulada 412,
respostas perdidas, reconciliação somente leitura, isolamento do grant,
expiração durante guarda/escrita, rejeição de confirmação indevida e ausência
de token nas representações de resultado/request. Não são testes de processos
concorrentes ou banco durável.

Durante a revisão local do candidato, regressões reproduziram cinco falhas
(quatro formas de evento incompatível e DELETE com resposta não vazia) e mais
uma falha de cancelamento com intervalo antigo após remarcação. Corrigidas
antes da publicação; suíte final 35/35. Isso descreve defeitos da versão
intermediária deste novo candidato, não do código publicado anteriormente.

Git blob SHA dos dois arquivos testados:

| Arquivo | SHA |
|---|---|
| `calendar_write_candidate.py` | `b8aada1366ac8c8455ebba80a1aad531a7d770cc` |
| `test_calendar_write_candidate.py` | `6ac39fcad8429b277cfad46592552193caf0e298` |

Suíte global NEXUS, Google real, PostgreSQL e fluxo Meta não foram executados
nesta rodada. Nenhuma execução CI, deploy, alteração de banco, agenda ou
mensagem. A branch conserva os workflows manuais herdados de #63.

## Documentação oficial consultada

- [Events insert](https://developers.google.com/workspace/calendar/api/v3/reference/events/insert): formato do evento/ID e parâmetros de criação.
- [Versões e ETags](https://developers.google.com/calendar/api/guides/version-resources): alterações condicionadas por `If-Match` e resposta 412.
- [Events patch](https://developers.google.com/workspace/calendar/api/v3/reference/events/patch): alteração parcial. PATCH consome três unidades; foi escolhido aqui para não reenviar campos não gerenciados. Revisar custo na integração.
- [Events delete](https://developers.google.com/workspace/calendar/api/v3/reference/events/delete): remoção, notificações e corpo de resposta vazio.
- [Events get](https://developers.google.com/workspace/calendar/api/v3/reference/events/get): leitura por identificador de evento.
