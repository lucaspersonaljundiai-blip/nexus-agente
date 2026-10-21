# Estado consolidado — 21/10/2026: 1.750 testes offline aprovados

**Versão integrada para revisão, não produção:** inclui as cinco frentes do NEXUS
e o demonstrador web estritamente fictício do PR #8. Evidência do CI:
https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39580100182
(1.750 testes em 57 módulos, seis grupos, sem falhas no commit inicial da
consolidação). Mudanças posteriores apenas de documentação requerem nova
checagem do workflow antes do merge.

Guia atual: `docs/CONSOLIDACAO_REVIEW_2026-10-21.md`.
Checklist obrigatório: `docs/CHECKLIST_PUBLICACAO_2026-10-21.md`.
Regressão: `python scripts/run_test_shards.py`.

**Google Agenda e WhatsApp reais não estão conectados; a hospedagem Render não
está confirmada; os nove gates de produção não estão concluídos.**
Nenhuma cobrança ou interação com paciente real está autorizada.

---

## Histórico preservado (não representa o status atual)

# Estado de desenvolvimento — 21/10/2026: 1.503 testes offline

Nova rodada das dez frentes: consulte `RELATORIO_10_FRENTES_1503_TESTES_2026-10-21.md`,
`docs/RODADA_3_10_FRENTES_2026-10-21.md` e `docs/CHECKLIST_PUBLICACAO_2026-10-21.md`.
Os 1.503 testes foram aprovados em **seis grupos** (1.272 atuais + 231 históricos),
sem qualquer chamada real a Meta, Google ou pacientes. O sistema **não está pronto para produção**.
Para repetir em CI local: `python scripts/run_test_shards.py`. O resto deste README preserva
anotações históricas de versões anteriores.

---

> **Etapa de 20/10/2026 — recuperação conservadora de mensagens (1.210 testes locais):**
> veja `README_ENTREGA_INCERTA.md` e `RELATORIO_RECUPERACAO_ENTREGA_1210_TESTES_2026-10-20.md`.
> O sistema **não está em produção**, não transmite mensagens reais nem escreve no Google Agenda.

# Atualização — Segurança de handoffs (1.192 testes, 20/10/2026)

A continuação mais recente introduz pausa atômica de leases de ofertas, revisão administrativa local e verificação de autorização de pré-envio. Leia **README_FENCING_HANDOFFS.md** e **RELATORIO_FENCING_HANDOFFS_1192_TESTES_2026-10-20.md**. Testes locais: 231 históricos + 961 atuais = 1.192 aprovados. Não houve conexão real a Google/WhatsApp nem implantação em clínica.

---

## NOVA ETAPA — Recuperação entre dois commits (20/10/2026)

**940 testes aprovados (231 históricos + 709 atuais).** A versão atual acrescenta
`nexus_adaptacao/calendar_saga.py` e `demo_calendar_saga.py`: intenção durável antes
de gravação num calendário *fictício*, reexecução idempotente após falhas, espelho
local com atualização atômica, conferência do evento externo após recuperação,
e estado `review_required` para divergências. Veja `README_SAGA.md` e
`RELATORIO_SAGA_2026-10-20.md`. São duas bases **SQLite simuladas**; nada foi
escrito no Google, enviado por WhatsApp ou integrado como confirmação real no
motor `DurableAgenda`.

---

## ETAPA GOOGLE — Leitura segura de múltiplas agendas (20/10/2026)

Barreira transacional multi-calendário, validação integral de cobertura e bloqueio de confirmações locais diante de colisão externa. Veja `README_GOOGLE_GATE.md` e `RELATORIO_GOOGLE_GATE_2026-10-20.md`. **Ainda sem OAuth real, sem escrita Google e sem WhatsApp.**

---

## NOVA ETAPA — Controle de integridade e retentativas (20/10/2026)

A versão atual acrescenta retentativas com espera e limite configuráveis, quarentena de falhas, diagnóstico local de agendamentos e bloqueio de confirmação se forem detectados conflitos. O comando `python run_tests.py` verifica a suíte integrada. Veja [`README_RELIABILITY.md`](README_RELIABILITY.md) e `RELATORIO_GUARDRAILS_2026-10-20.md`.

**PILOTO LOCAL SOMENTE. Nenhum envio real, nem escrita no Google Agenda.**

---

> **Atualização 20/10/2026 — 773 testes aprovados (231 históricos + 542 atuais), fila de handoff persistente:** veja `README_OUTBOX.md` e `RELATORIO_OUTBOX_2026-10-20.md` para o total verificado no ambiente atual. Ela preserva toda a cascata anterior, evita perdas de propostas preparadas após falhas e não envia mensagens reais.

---

> **Atualização 20/10/2026 — Motor de cascata entregue:** 752 testes aprovados (231 históricos + 521 atuais). Consulte `README_CASCATA.md` e `RELATORIO_CASCATA_2026-10-20.md`. Os números abaixo representam etapas anteriores e foram mantidos como histórico. Nenhum Google Agenda ou WhatsApp foi conectado nesta nova etapa.

---

# Assistente NEXUS — Módulo complementar de múltiplas especialidades

## Objetivo

Esta entrega é **aditiva e offline**. Fornece uma camada de compatibilidade de regras de elegibilidade para clínicas e profissionais que utilizam agendas: medicina, odontologia, fisioterapia, psicologia, nutrição, estética e outras especialidades.

**Não é uma nova versão da aplicação 0.9**, nem substitui seu motor, fila, persistência, Google Agenda ou testes. Sem acesso aos bytes do ZIP histórico, não se pode atestar integração real nem rodar os testes legados.

## Implementado

- Regras de serviços parametrizadas por especialidade, duração e intervalos.
- Restrições de profissional ativo e compatível, local, recursos e preferências do paciente.
- Consentimento para contato e bloqueio quando há aprovação humana exigida.
- Detecção de conflitos de profissional, equipamento, sala e do mesmo paciente (com fuso).
- Cancelamento pendente continua ocupado; somente cancelamento concluído libera vaga.
- Lista de **todas** as opções elegíveis de uma vez, sem múltiplas propostas sequenciais ou limite artificial.
- Proteção contra duplicatas de vagas na lista, sem inventar horários.
- Redação simples para mensagem única e sem promessa de disponibilidade definitiva.
- Testes unitários independentes, com exemplos de várias especialidades e dados fictícios.

## Ainda não implementado / deliberadamente não conectado

- Alteração na agenda real, credenciais OAuth, WhatsApp/Telegram, confirmação de consultas, persistência/recuperação, auditoria persistente, remarcações em cascata reais.
- A seleção final ainda exige **aceite explícito, nova leitura do calendário, checagem ETag, tratamento de concorrência e confirmação transacional** no motor original.
- O módulo não toma decisões clínicas nem recomenda tratamentos.

## Como testar

```bash
cd assistente_nexus_multiespecialidades
python -m unittest discover -s tests -v
```

Requer Python 3.10+ com suporte IANA timezone (ex.: America/Sao_Paulo).

## Integração futura com a versão 0.9

1. Abrir `nexus_dentario_v09_google_somente_leitura.zip` e executar sua suíte completa.
2. Identificar como o motor carrega vagas, atendimentos e versões de eventos.
3. Criar mapeamento dos objetos do motor para `ServiceProfile`, `OfferRequest`, `Slot` e `Appointment` **sem substituir persistência nem algoritmos existentes**.
4. Usar `available_options` somente sobre **vagas lidas e verificadas** pela v0.9, sem gerar disponibilidade artificial.
5. Oferecer todas as opções por um único envio, aceitar escolha explícita e revalidar no motor 0.9 antes da escrita, se autorizada.
6. Após confirmar mudança, gerar a nova vaga liberada e voltar à lista de espera, com limitação de loops e registro de auditoria.
7. Testar no calendário fictício, só com autorização específica para escrita.

**Importante:** duração de serviços e seus recursos devem ser configurados pela equipe responsável de cada clínica; os exemplos dos testes não são recomendações clínicas.

## Demonstração local

```bash
python demo.py
```

Resultado esperado: uma vaga fictícia ocupada é excluída, e todas as outras são apresentadas numa única mensagem ao paciente fictício. Não há conexão externa.

## Extensão de calendário ICS e fluxo de confirmação (20/10/2026)

O pacote foi ampliado de 52 testes de regras para **108 testes independentes aprovados**:
- 52 testes de regras para múltiplas especialidades;
- 40 testes de respostas, cancelamentos, antecipação em cascata e concorrência local;
- 16 testes de importação conservadora de ICS e integração offline com bloqueios externos.

Nova API: `nexus_adaptacao.calendar_ics.import_ics_busy_events(ics_text, professional_id=..., unit_id=..., default_timezone=...)` lê eventos `VEVENT` ocupados e converte para bloqueios do profissional correspondente. Não armazena assunto/descrição do compromisso.

O `SimulatedAgenda(..., external_blockers=...)` considera bloqueios do ICS ao verificar ofertas. `replace_external_blockers(..., now=...)` simula a atualização externa da agenda e força nova checagem antes de confirmar a escolha. Esses bloqueios não são persistidos nem sincronizados com calendário real.

Limitações de segurança: calendários ICS com recorrência ou horários ambíguos são **rejeitados integralmente**. Cada importação corresponde a um profissional explicitamente designado. Não há suporte a vários calendários concorrentes, Google Agenda OAuth, bloqueio de horário transacional entre servidores, confirmação real na agenda ou envio de mensagens. A validação com registros de produção permanece pendente.

Demonstração baseada nos três eventos **fictícios** enviados ao projeto:

```bash
python demo_agenda_ics.py
```

Teste da suíte completa:

```bash
python -m unittest discover -s tests -v
```

A aplicação legada versão 0.9 e a suíte histórica ainda não foram lidas e **não** podem ser consideradas integradas ou verificadas. O trabalho é complementar e mantém intacto o protótipo anterior.

## Etapa posterior — Google Agenda SOMENTE LEITURA (20/10/2026)

**Nova entrega aditiva:** `nexus_adaptacao/google_readonly.py`, `check_google_readonly.py`,
`demo_google_readonly_simulado.py`, testes `test_google_readonly.py` e
`test_google_flow.py`.

- A consulta real prevista usa exclusivamente `GET /calendar/v3/calendars/{id}/events`
  com `singleEvents=true`, paginação completa e campos mínimos (ID, status,
  transparência, início, fim). Não importa título, nome de paciente ou descrição.
- Eventos cancelados ou explicitamente livres são ignorados; os demais são
  considerados ocupados. Eventos malformados, página ausente, erro HTTP ou
  paginação incompleta bloqueiam o uso dos resultados.
- O adaptador converte eventos em `Appointment` de bloqueio, para alimentar
  `SimulatedAgenda(external_blockers=...)`. **Não cria vagas** e **não faz escrita**.
- A suíte total desta entrega: **151 testes offline aprovados**, compreendendo
  os 108 anteriores, 38 do novo adaptador e 5 de integração com o motor em memória.
- O script de demonstração não usa a rede e utiliza somente pacientes fictícios.
- A conexão existente do Google Agenda **no ChatGPT** não fornece OAuth
  automaticamente a scripts hospedados. O Work precisará concluir OAuth de
  leitura, consentimento e renovação segura de credenciais, numa infraestrutura
  apropriada, antes de chamar Google API de verdade.
- A agenda `NEXUS — TESTES` foi localizada via conector autorizado e lida
  **somente para consulta** em 20/10/2026; estava vazia entre 20/10 e 20/11.
  Nenhum evento foi criado, editado, cancelado ou excluído.
- A versão histórica 0.9 continua SEM INTEGRAÇÃO. Não somar 151 com a antiga
  contagem de testes como se fosse uma suíte integrada verificada.

### Como reproduzir

```bash
cd assistente_nexus_multiespecialidades
python -m unittest discover -s tests -v
python demo_google_readonly_simulado.py
```

### Consulta real SOMENTE após configuração do Work

O access token OAuth **não** deve ser escrito em chat, arquivo, repositório nem
comando de terminal (histórico). Injete-o por mecanismo seguro de segredo/ambiente,
renovando-o conforme documentação do provedor. Token limitado a
`https://www.googleapis.com/auth/calendar.events.readonly`.

```bash
python check_google_readonly.py \
  --calendar-id '<ID_DE_AGENDA_DE_TESTES>' \
  --professional-id 'profissional_ficticio' \
  --unit-id 'clinica_piloto' \
  --start '2026-10-20T00:00:00-03:00' \
  --end '2026-11-20T00:00:00-03:00'
```

O comando apenas relata QUANTOS bloqueios existem e um fingerprint, sem título
ou nome. Não funciona sem token configurado, falhando com mensagem controlada.
Nunca execute esse comando com calendário pessoal ou de produção sem aprovação
específica do responsável.

**Ainda ausente:** credenciais OAuth, refresh automático, persistência, detecção
incremental de cancelamento, múltiplos calendários, transações atômicas reais,
autorização de escrita, orquestração contínua e integração de mensagens. Isso
será objeto de implantação pelo Work, com testes adicionais.

## Atendimento por mensagens — etapa aditiva offline (20/10/2026)

A nova camada `nexus_adaptacao.conversations.SimulatedMessaging` recebe uma oferta
já calculada, exibe **todas** as opções em uma mensagem, aceita um número e
solicita confirmação explícita em mensagem posterior. Ela usa `SimulatedAgenda`
para revalidar disponibilidade antes de registrar qualquer alteração **somente
na agenda em memória**. Também trata recusas, opt-out, pedido de atendimento
humano, expiração, mensagens duplicadas e respostas ambíguas.

```bash
python demo_atendimento_automatico.py
python -m unittest discover -s tests -q
```

Foram acrescentados **54 testes**, totalizando **205 testes offline aprovados**
na camada complementar. A versão 0.9 histórica **não foi integrada** e não deve
ser contada como testada. Os scripts não enviam mensagens reais, não autenticam
pacientes e não gravam Google Agenda. Leia `../RELATORIO_E_ENTREGA.md` e
`../PROMPT_WORK_CONTINUACAO.md` antes de implantar em infraestrutura real.

## Histórico cronológico individual — módulo experimental

O arquivo `nexus_adaptacao/patient_history.py` adiciona **histórico de cada paciente** com
agendamento, data, primeira consulta/retorno, forma de pagamento, convênio/plano,
remarcações (data antiga e nova), cancelamentos e faltas, preservando o autor da alteração.
Um retorno pode apontar para a consulta anterior pela propriedade `return_of_ref`.

Um registro clínico **separado** associa a cada atendimento o motivo relatado,
exames que a pessoa informou que levaria, exames efetivamente apresentados (quando
registrado por um profissional), data, fonte e observações. A informação é histórica,
sem diagnosticar nem afirmar que exames foram entregues quando só foram anunciados.

O histórico administrativo de agendamento não retorna textos de motivo/exames;
o briefing que contém esses textos exige papel `clinician`, em **demonstração local**.
Isso NÃO é um prontuário eletrônico completo e NÃO deve ser considerado seguro para
uso real sem autenticação clínica adequada, criptografia de dados em repouso,
controle de permissões, consentimentos/base legal, retenção e proteção LGPD.

Reproduza com `python demo_historico_paciente.py` e
`python -m unittest discover -s tests -p 'test_patient_history.py' -v`.
Não exporte motivos/exames para o Google Agenda, painel comercial ou logs.

### Etapa seguinte: reconciliação e simulador CAS (20/10/2026)

Leia `README_RECONCILIATION.md`. Esta extensão é **somente demonstrativa**,
contém 45 testes próprios, totaliza 881 testes nas duas suítes e nunca grava
no Google Agenda real. O relatório completo explica o que ainda impede
implantação em produção.

## Continuação 20/10/2026 — fluxo de confirmação em duas fases (apenas offline)

Veja [README_BOOKING_BRIDGE.md](README_BOOKING_BRIDGE.md) e execute `python demo_booking_bridge.py`.
Esta etapa mantém a versão histórica e a simulação de agendamento anteriores,
mas acrescenta um caminho **opt-in** com estados solicitada, pendente, confirmada
no simulador e revisão humana. **Não habilita Google Calendar, WhatsApp ou
agendamentos de pacientes reais.**

## Continuação 20/10/2026 — adaptador simulado de status WhatsApp

Leia [README_WHATSAPP_SANDBOX.md](README_WHATSAPP_SANDBOX.md). O adaptador
`whatsapp_sandbox.py` valida assinaturas de callbacks **fictícios**, isola clínicas
e deduplica estados sem transmitir mensagens. Foram acrescentados 21 testes
novos à suíte, perfazendo **1.231 testes aprovados** (231 históricos + 1.000
atuais), executados em grupos. **Não é conexão operacional com a Meta** nem
processa respostas de pacientes.
