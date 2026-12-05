# Spec: retomada da oferta após falha de acesso à Agenda (primeira entrega do #359)

- Status: rascunho (código já no PR #360; spec escrita depois, pelo loop de programação)
- Aprovada por / data: pendente (Lucas)
- Issue: #359 · PR: #360 · Base: `review/v8-consolidated-release-20261204`

## Contexto
Quando o paciente termina o questionário e o worker vai buscar horários (fase `NEEDS_OFFER`),
a leitura da Agenda pode voltar `ACCESS_RENEWAL_REQUIRED` (autorização vencida). Hoje o worker
manda a mensagem de retomada (`resume`), fica esperando, e quando a Agenda volta manda a oferta
normal, sem dizer ao paciente que houve uma interrupção. O caso piloto está em #348.
O #359 pede retomada proativa ampla; esta entrega cobre só uma fatia: busca inicial de horários,
modo texto, falha de acesso à Agenda.

## Comportamento esperado
1. Em `NEEDS_OFFER`, se a checagem de acesso volta `ACCESS_RENEWAL_REQUIRED`, o worker grava no
   estado durável da sessão `calendar_recovery_pending = true`. Isso sobrevive a reinício do worker.
2. Enquanto a Agenda não volta, nenhum tick envia mensagem nova (só o `resume` já existente, uma vez).
3. Quando uma leitura da Agenda dá certo **e há horários válidos**, a oferta (`offer`) leva no início:
   "Desculpe pela interrupção. Consegui consultar a agenda novamente. Suas respostas estão salvas e
   podemos continuar de onde paramos." O paciente não precisa escrever nada antes.
4. O aviso entra na mesma mensagem e no mesmo envio durável da oferta (mesmo outbox, mesma chave),
   então não há mensagem extra nem duplicata.
5. Na oferta de retomada, `calendar_recovery_pending` é apagada. `offer_after_calendar_recovery`
   fica no estado `OFFERED` de propósito (a mensagem é refeita a partir do estado ao reenviar/conferir,
   então precisa continuar igual) e é apagada na próxima oferta; essa oferta seguinte sai sem o
   pedido de desculpas. (Redação corrigida após o ensaio 4a.)
6. As respostas do questionário ficam iguais; nada é reservado automaticamente.
7. Sessão vencida durante a falha termina `EXPIRED`, sem ler a Agenda e sem oferta.
8. Se o envio da oferta de retomada fica incerto (sem ACK), a sessão vai para `HOLD` (revisão) e
   não reenvia.
9. Modo voz: o aviso **não** é colocado (a narração aprovada continua igual). Fica para outra entrega.

## Fora de escopo (o que NÃO pode mudar)
- Fluxos já provados: BOOKED 19/11 e 02/12; sessão protegida `v8s-solo-20261119-a`.
- Janela de atendimento, outbox, reconciliação, flags de segurança, `NEXUS_V8_INTAKE_MODE_ENABLED` desligada.
- Ainda pendente do #359: renovação administrativa da autorização, prova real de leitura/escrita,
  os três pacientes do piloto, aviso em modo voz, modelo fora da janela do WhatsApp, retomada em
  outras etapas e outras dependências (banco, worker, entrega), sessões nativas/multipaciente.

## Riscos
- O aviso aparecer sem ter havido falha: só é ligado se a marca durável existir (critério 1/5).
- Pedido de desculpas repetido a cada tick: a marca é apagada na transição para `OFFERED`.
- Fora da janela de 24 h do WhatsApp a oferta não sai como texto livre; esta entrega não muda isso
  (continua valendo a regra atual da janela).

## Critérios de aceite (cada um aponta para um teste)
- [x] C1, C2, C3, C4, C5, C6 — `tests/test_v8_session_worker.py::WorkerTest::test_calendar_access_recovery_resumes_without_new_input_or_duplicate_send`
- [x] C1, C2, C3, C6 com 170 min de falha e reinícios — `...::test_calendar_recovery_after_170_minutes_and_restarts`
- [x] C7 — `...::test_expired_session_does_not_send_recovery_offer`
- [x] C8 — `...::test_unknown_recovery_send_holds_without_replay`
- [x] C9 (voz sem aviso) — `...::test_voice_session_recovery_offer_keeps_approved_narration_without_notice` (proteção: passa com o código do PR; falha se a guarda `audio_enabled is not True` for removida).
- [x] Contrato congelado — `tests/test_v8_state_contract.py` continua passando.

## Plano de teste
- Local: `pytest tests/test_v8_session_worker.py tests/test_v8_session_flow.py tests/test_v8_session_protocol.py tests/test_v8_state_contract.py`.
- Vermelho antes: com `scripts/` da base (133cef5), os dois testes de comportamento falham; os dois
  de segurança (C7, C8) já passavam na base, como esperado para regressões de proteção.
- CI: passo novo em `.github/workflows/v8-infrastructure-concurrency.yml` roda os três módulos.
- Ensaio 4a (Postgres local só com grants de produção): feito em 05/12, PASS (ver abaixo).
- Revisão independente 4b: pendente (pacote Reversa ausente no ambiente do loop).

## Ensaio 4a (05/12/2026, SHA 506dd8b, ambiente local descartável)
Montagem: Postgres 16 local com SCRAM; dono `nexus_inbox_teste` **sem superusuário** aplicou as
mesmas 9 migrações do CI; receptor = app WSGI real `V8SessionApplication` + `V8SessionIngress`
(em processo, sem gunicorn) com `V8SessionStore` conectado como `nexus_v6_runtime` (LOGIN, NOINHERIT,
só os grants das migrações: SELECT em sessions/outbox, INSERT+SELECT no inbox). Worker =
`SessionCoordinator` real + `V8SessionStore` no dono, relógio do próprio banco (sem tempo
adiantado: esperas reais de 61 s entre checagens). Meta e Agenda falsos, sem rede. Fixture
sintética do `test_v8_session_integration_pg`.

Resultados:
- PASS receptor: webhook assinado → 200; assinatura falsa → 403 sem mudar a revisão; runtime
  tentando `UPDATE` em `v8_session_sessions` → `InsufficientPrivilege`.
- PASS falha da Agenda (`ACCESS_RENEWAL_REQUIRED`): 1 só `resume`; `calendar_recovery_pending=true`
  gravado no banco; 2 reinícios do worker com a Agenda ainda fora → nenhuma mensagem nova,
  respostas iguais.
- Observado (comportamento já existente, não é desta mudança): se o paciente escreve durante a
  falha, recebe 1 `status`: "Seu pedido está salvo. O acesso à agenda precisa ser restabelecido
  para continuar." O C2 vale para ticks sem mensagem do paciente.
- PASS Agenda volta: 1 só oferta, `ACCEPTED` no outbox, com o aviso "Consegui consultar a agenda
  novamente"; `calendar_recovery_pending` apagada; respostas iguais; nenhuma reserva.
- PASS reinício depois da oferta: nenhum reenvio. Runtime enxerga o outbox (3 linhas) só por SELECT.
- Achado de redação: `offer_after_calendar_recovery` continua no estado `OFFERED` (o C5 foi corrigido
  acima; o teste de unidade já cobria o que importa: oferta seguinte sem desculpas).
- NÃO TESTADO: processo inteiro `scripts.v8_session_worker` e gunicorn (exigem credenciais
  Meta/Google reais e o vínculo fixo do solo); modo multipaciente.
- Fora desta mudança: `test_v8_session_integration_pg::test_image_plans_survive_restart...` falha
  neste ambiente igual na base `review/v8-consolidated-release-20261204` (não está no CI).

## Plano de rollback
Redeploy do SHA anterior. As marcas novas são campos opcionais no JSON de estado; código antigo
as ignora, então voltar não exige migração.
