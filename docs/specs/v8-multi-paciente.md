# V8 multi-paciente: atendimento de qualquer número, sem cadastro prévio

**Estado em 03/12/2026.** Especificação. Ordem do dono (Lucas, 03/12): o Nexus recebe mensagem de qualquer pessoa, responde, agenda no Google Agenda e confirma, sem cadastrar número. Nada aqui liga pacientes reais: isso depende do número oficial do WhatsApp Business, do aviso LGPD (PR #296) e de confirmação escrita do dono.

## O que prende o V8 a um número (achados no código)
1. `NEXUS_V8_SESSION_BINDING_JSON` (env) fixa `session_id`, `sender`, `phone_id`, `clinic_id`, `calendar_id`. O receptor (`v8_session_wsgi.V8SessionIngress.receive`) compara cada mensagem com esse remetente único e usa `session_id` do env como identidade de roteamento.
2. O worker (`v8_session_worker`) coordena uma única `session_id`.
3. `v8_intake_store.prepare_once` exige uma preparação explícita por remetente, com `request_ref` e prazo ≤ 24 h.
4. Depois de BOOKED e passada a consulta, a resposta é `_past_text` ("fale com a clínica"); nenhum atendimento novo abre.

## Desenho alvo (em partes, cada uma com teste e PR)
- **Parte 1, roteamento por remetente.** O receptor autentica a assinatura da Meta, calcula `sender_digest` do remetente real e acha, no banco, o atendimento ativo desse digest. Sem atendimento ativo, cria um intake novo (identidade `v8s-` derivada do digest e de um contador), sem passo manual. O binding do env passa a fixar só `phone_id`, `clinic_id` e `calendar_id`.
- **Parte 2, worker multi-sessão.** O worker lista atendimentos ativos e coordena cada um com o lock e a revisão já existentes, sem compartilhar estado entre números.
- **Parte 3, consulta passada reabre.** Mensagem nova depois de uma consulta passada abre atendimento novo; a resposta "já foi realizada" só vale para perguntas de status.
- **Parte 4, agenda.** Cada reserva liga o evento ao paciente; sem sobreposição entre pacientes; o profissional não é mais o mesmo número do paciente (hoje `patient_sender == professional_sender`).
- **Parte 5, produção.** Número oficial, LGPD, limites de envio e a regra "dado fictício" trocada por escrito pelo dono.

## Invariantes a preservar
Sessão protegida `v8s-solo-20261119-a` imutável; histórico append-only; autenticação da Meta antes de qualquer leitura de estado; nunca duplicar reserva ou evento; nenhuma credencial em log; migrações SQL com hash conferido antes de aplicar.

## Pendências do dono
Número oficial do WhatsApp Business; publicação do aviso LGPD; decisão sobre profissional separado do paciente.

## Verificação formal (TLA+)
`tla/V8MultiPaciente.tla` modela atendimento por paciente, reentrega de mensagem, reserva de horário compartilhado, evento no Calendar com retry, consulta passada, reabertura e cancelamento. Invariantes: sem reserva dupla, um evento por horário, resposta só ao dono, dono da reserva consistente, evento sempre com dono, consulta passada libera o horário.
Resultado (3 pacientes, 2 horários, até 2 atendimentos por paciente, 20 269 estados gerados, 3 537 distintos): **nenhum contraexemplo encontrado nesses limites**. Não é prova do código real. Verificação de não vacuidade: três mutações deliberadas (reabertura alcançável, Claim sem checar dono, resposta cruzada) são pegas pelo TLC. Segurança apenas, sem vivacidade nem justiça. Não modelado: profissional separado, confirmação dupla, tempo real, falhas do WhatsApp.
Rodar a cada revisão: `tools/run_tla.sh` (ou `python -m unittest tests.test_tla_specs`).


## Travas do número único encontradas (03/12, grep no código)
O número de teste está fixo em 8 módulos, em camadas independentes: receptor (`v8_session_wsgi`), banco de sessões (`v8_session_store`), intake (`v8_intake_store`, `v8_intake_protocol`), fluxo (`v8_session_flow`), renovação da política do Calendar (`v8_calendar_policy_renewal`), envio de mídia e boas-vindas (`v6_private_welcome_media`, `v7_private_media_upload`), configuração do piloto (`v6_private_pilot_config`) e a autoridade de envio da Meta (`permits_binding` por telefone). Além disso, `phone_id`, a clínica `nexus-piloto` e a agenda isolada são constantes. A credencial do Google e a janela de escrita são de escopo finito (24 h, uma agenda). Tirar essas travas é mudança de autoridade, não de lógica: cada camada precisa de decisão explícita do dono e de prova em banco real antes de ligar para pacientes.

## Estado das partes (03/12, fim do dia)
- **Parte 1, receptor por remetente: feita.** PR #320, atrás de `NEXUS_V8_MULTI_PATIENT=YES` (desligada). 735 testes V8 passam; 3 testes de integração contra Postgres local com o esquema V8 (dois remetentes, reentrega idempotente, assinatura inválida).
- **Parte 2, worker multi-sessão: pendente de decisão do dono.** O fluxo atual de aprovação é um papel de teste: o prompt ao "profissional" diz "Profissional — teste… Neste teste, aprova este horário?", só é aceito com `self_review_approved` e parte do princípio de que paciente e profissional são o mesmo número. Para vários pacientes há duas escolhas: (A) reserva direta, a confirmação do paciente em dois toques basta e o médico só vê a agenda; (B) aprovação do médico real, que exige um papel novo no protocolo assinado (tokens, destinatário e roteamento por `context.id` das respostas do médico). A escolha muda a regra de negócio da clínica.
- **Partes 3-4:** dependem da parte 2.
- Também pendentes: número oficial do WhatsApp Business, aviso LGPD (#296), credencial do Google e janela de escrita para produção (hoje de escopo finito, 24 h, uma agenda).

## Como ligar (quando o dono decidir) e o que foi provado
Variáveis, receptor e worker: `NEXUS_V8_MULTI_PATIENT=YES`, `NEXUS_V8_PHONE_ID=<phone_number_id da Meta>`, `NEXUS_V8_PROFESSIONAL_SENDER=<número do profissional, diferente do paciente>`; no worker também `NEXUS_V8_FRESH_INTAKE_ENABLED=YES` e as flags já existentes. Sem `NEXUS_V8_MULTI_PATIENT` nada muda (V8 solo).
Provado em `tests/test_v8_multi_e2e_pg.py`, contra Postgres local com o esquema V8: duas pacientes fictícias percorrem questionário, oferta, dois toques e reserva (com a verificação real de evidência), em horários distintos, sem mensagem cruzada e sem nenhuma ao número do profissional. A mensagem que abre o atendimento conta como a primeira dele (`opened_by_message_at`, no máximo 10 min de recuo, só em modo multi).
Não provado/pendente: Google Calendar real (credencial e janela de escrita de produção), envio real pela Meta com número oficial, cancelar/remarcar/lembrete T−10 no modo multi, aviso LGPD (#296), carga com dez conversas simultâneas, e a renovação da política do Calendar (`v8_calendar_policy_renewal`) que ainda é solo.

## Caixa de número novo (opção A, aprovada por Lucas em 03/12/2026)

Em produção o receptor roda como `nexus_v6_runtime`, que só lê as tabelas de atendimento e só insere nas caixas de entrada
de atendimentos já existentes. Abrir atendimento (INSERT em `v8_intake_states`/`v8_intake_events`, leitura com bloqueio) é negado.

- **Receptor** (`open_new=False`): remetente sem atendimento ativo → a mensagem assinada é só ANEXADA a
  `v8_multi_unrouted_inbox` (INSERT-only; sem SELECT/UPDATE/DELETE). Nenhum atendimento nasce no receptor.
- **Worker** (dono, `UnroutedDrain`): reverifica a assinatura, ordena por horário da Meta, abre o atendimento e roteia a
  mensagem; grava o desfecho em `v8_multi_unrouted_done` (OPENED/ROUTED/EXPIRED/CAPPED/DENIED). Mensagem com mais de 9 min
  não abre atendimento (EXPIRED, sem retry); teto de novos atendimentos por 24 h: `NEXUS_V8_MULTI_DAILY_NEW_CAP` (padrão 50).
- **Banco**: `migrations/v8_multi_unrouted.sql`, aplicada só pelo dono, ANTES de ligar o código novo. A trava de ACL exata
  (`v7_runtime_grants_allowed`) aceita `INSERT` nessa tabela somente junto com o conjunto de intake.
- **Verificação**: `tests/test_v8_multi_unrouted_pg.py` (papel restrito de verdade), `tools/ensaio_receptor.py` (gunicorn real,
  TLS+SCRAM, mesmos nomes de banco/papel, 10 números novos) e TLA+ (`Enqueue`/`WorkerOpen`, invariante `QueueOnlyWithoutRoute`).
- **Fora do escopo/pendente**: retenção/purga da caixa (job do dono), LGPD (#296), resposta 200 para recusas definitivas.
