# NEXUS — autorização de alteração vinculada à consulta no laboratório

Base desta rodada: `f7c82ab1672ff6e63320ba172764e8b22a56e08d`, PR #86 DRAFT.
O código está em `nexus_adaptacao/pilot_patient_request_gate.py`. É um consumidor
local de autorização revisada, desativado por padrão, com provedores simulados.
**Não implementa autenticação WhatsApp nem aprova um piloto com pessoas.**

## Problema e comportamento

O fluxo protegido já permitia adiar uma consulta por pedido próprio, mas recebia
a origem `patient` de código interno confiável. Essa flag não pode virar uma
permissão escolhida pelo cliente. O novo caminho recebe somente uma referência
de recibo; identidade, ação e seleção vêm de um resolvedor configurado pelo host.
Não busca paciente por telefone, nome ou `context.from` de mensagem citada.

Após verificação independente de autoridade sobre a consulta, o host emite uma
autorização de uso único. Ela vincula clínica, canal, contato, paciente fictício,
consulta, operação (`reschedule` ou `cancel`), oferta e destino exatos. O prazo
máximo é de 20 minutos. O token tem 32 bytes aleatórios; apenas seu SHA-256 é
armazenado. Há referência da revisão para rastreio, sem tratá-la como prova.

Na confirmação explícita, a autorização é consumida **na mesma transação SQLite**
que registra a operação no `AdvanceBridge` ou `CancelBridge`. Não há novo journal
de operações nem cópia do coordenador de calendário. Se o INSERT do bridge falhar,
a autorização, a reserva temporária e a mudança de estado são revertidas juntas.
O retorno inicial continua `pending_external`, sem liberar a vaga original nem
afirmar confirmação final. A execução/reconciliação usa o bridge já existente.

## Autoridades e limites de confiança

| Entrada | Autoridade necessária | O que o código verifica |
|---|---|---|
| `issue_after_review` | Host após verificação independente da consulta e do solicitante | Paciente da consulta, vínculo prévio com evento simulado, permissão de contato e elegibilidade |
| `review_ref` | Registro independente de revisão | Referência presente; **não** prova que a revisão aconteceu |
| `resolve_receipt(receipt_ref)` | Custódia autenticada e imutável de ingresso, oferta enviada, seleção e ato explícito | Tipo/ID do retorno, correspondência exata com autorização e ordem temporal |
| `PatientActionReceipt` | Produzido pelo resolvedor confiável, nunca desserializado diretamente de JSON público | Clínica, contato, canal, consulta, operação, oferta, destino e `acting_for=self` |
| `_authorize` nos bridges | Guarda interna do host, não parâmetro de endpoint | Executa dentro da transação final e nos caminhos de replay |

**Um resolvedor falso com dados coerentes passa:** um teste registra essa limitação
explicitamente. A classe e o token não provam identidade clínica, recebimento de
WhatsApp, representação de terceiro, consentimento clínico ou Google WRITE.
O emissor e o resolvedor não podem ser expostos como APIs públicas. As entradas
internas antigas dos bridges continuam confiáveis; este incremento não as torna
uma fronteira geral de autenticação. Não há rota HTTP nova ou ligação a produção.

A resolução do recibo acontece fora da transação SQLite. Somente a revogação do
token local e os estados locais são revalidados atomicamente neste incremento.
Revogações concorrentes na custódia externa/ACL exigem claim ou prova de versão
coordenados pelo adaptador real; este código não oferece uma transação distribuída
entre a autenticação do WhatsApp e a agenda. O teste de revogação concorrente é
da autorização local, não dessa fronteira externa ainda pendente.

O contrato de referência consultado é
[Trinity, identidade e solicitante, `f6678cb0`](https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/f6678cb096fc3fa416795035d6a7a3d51bf030ca/nexus_integrado/docs/TRINITY_CONTACT_REQUEST_IDENTITY_HANDOFF_20261024.md).
Ele separa `contact_ref` de paciente e exige capacidade nova para remarcação ou
cancelamento. A custódia real A/B, o produtor do recibo e a autorização do worker
permanecem na frente de integração; nenhum arquivo dessa frente foi modificado.
O exemplo deste incremento NÃO reaproveita autorização de CREATE para CHANGE.

## Casos e tratamento

- Outro contato/canal/clínica, outra consulta, outra oferta ou outro destino:
  rejeitar, sem consumir autorização nem alterar a agenda.
- Pedido por terceiro, mera seleção ou confirmação ambígua: rejeitar; o futuro
  adaptador deve encaminhar a humano, sem alegar que já enviou um aviso.
- Token revogado, expirado ou recibo anterior à emissão/no futuro: rejeitar.
  A expiração da própria oferta também pode bloquear antes da guarda.
- Consulta mudou após a revisão: nova revisão necessária. O fingerprint inclui
  o comando de origem confirmado, detectando inclusive sair de H1 e voltar a H1.
- Retirada de permissão de contato antes da aceitação: bloquear. A revogação
  durante a leitura do provedor é verificada antes do commit de staging.
- Mesma confirmação reaparece após reinício ou expiração: somente replay exato
  pode consultar o resultado já registrado; não cria uma operação nova.
- Outro recibo usando o token consumido ou mesmo recibo com conteúdo alterado:
  rejeitar. O mesmo ID de mensagem, por clínica/canal, não autoriza outra mudança.
- Duas respostas concorrentes: uma autorização consumida. Replay da mesma resposta
  é idempotente; respostas diferentes disputando o mesmo token não vencem juntas.
- Revogar depois do aceite não desfaz a operação já registrada. Retificação exige
  reconciliação/pedido próprio; o token não é mecanismo de compensação externa.

O SQLite conserva os registros para o ensaio. Não foi definida retenção de dados
reais nem executada migração de produção. Workers legados que ignoram a guarda não
podem ser expostos ao canal; o adaptador final precisa de autorização em todos os
caminhos relevantes e de revisão da persistência em PostgreSQL.

## Mapeamento concreto do roteiro sintético

O teste `test_four_role_flow_rejects_bruno_cancelling_ana_then_recovers_one_vacancy`
usa `PilotLab` e a fixture existente, sem inventar cadastros reais:

| Campo | Valor/origem no ensaio |
|---|---|
| `clinic_id` | `lab.clinic`, da fixture validada |
| paciente da consulta | `ana`, conferido contra `lab.initial_ids['ana']` |
| `booking_id` | Gerado pelo `BookingBridge` durante o seed fictício |
| `channel_ref` | `synthetic-channel` |
| `contact_ref` autorizado | `synthetic-contact-ana`, atribuído pelo host do teste |
| contato adversarial | `synthetic-contact-bruno` |
| `request_id` | Gerado no servidor por emissão; imutável nos replays |
| `receipt_ref` / `source_message_ref` | IDs distintos do resolvedor fictício do teste |
| autorização de cancelamento | Sem `offer_id` e sem novo destino |
| oferta de remarcação | Oferta `patient`, unitária, criada no estado durável |

Bruno tentando cancelar Ana e uma declaração de representação por terceiro são
rejeitados com posições preservadas. O recibo fictício de Ana passa; após o commit
do cancelamento, a cadeia existente Bruno→H1, Carla→H2, Diego→H3 termina com **uma
vaga recuperada**, duas antecipações e zero mensagens reais. Os quatro papéis não
confirmam quantas pessoas humanas participarão nem constituem convocações.

## Validação desta composição

Executado em 24/10/2026 às 09h40 BRT: **173 testes em 8 módulos, zero falhas,
erros ou skips**, mais o cenário principal `passed_offline`. São 26 testes novos
da guarda, 53 de antecipação, 44 de cancelamento, 12 de adiamento, 8 de single-slot,
8 do outbox, 13 da quota e 9 da fixture. Isso encerra as pendências de execução
local dessas suítes registradas pelas rodadas anteriores. Contagens históricas
de 245/482 ou da primeira rodada de 94 não são somadas a este total.

```bash
cd nexus_integrado
python3 verify_pilot_flow.py \
  --report-dir /tmp/nexus-patient-request-gate-review \
  --suite test_pilot_patient_request_gate.py test_advance_bridge.py \
  test_cancel_bridge.py test_patient_postponement.py \
  test_pilot_single_slot_cascade.py test_pilot_contact_policy_outbox.py \
  test_pilot_contact_policy_sqlite.py test_pilot_fixture_contract.py
```

Evidências: [relatório e hashes](evidence/patient-request-gate-20261024/verification.json),
[log completo](evidence/patient-request-gate-20261024/verification.log),
[cenário](evidence/patient-request-gate-20261024/scenario.json).
`git diff --check` e compilação dos arquivos Python alterados também passaram.
É execução própria, não revisão independente nem CI externa.

## Próxima composição

O adaptador do canal deve produzir o recibo a partir da custódia real e verificar
autoridade da consulta antes da emissão. A confirmação precisa corresponder à
oferta efetivamente enviada, à mesma seleção e ao remetente atual. A revisão de
autoridade não deve exigir uma saída do WhatsApp: o canal continua sendo a jornada
pretendida; seu mecanismo concreto ainda precisa ser integrado e ensaiado.

Continuam pendentes: identidade e prova de autoridade reais, integração PostgreSQL,
agenda oficial e eventual sincronização com software da clínica, entrega ao
paciente, aviso ao dentista e gates P1–P8/#47. Sem merge, deploy, escrita real,
credenciais, mensagens externas ou custo. **Pronto para ensaio local; NO-GO E2E.**
