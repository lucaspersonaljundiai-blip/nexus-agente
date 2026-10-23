# Morpheus — cenários operacionais independentes, 23/10/2026

## Ambiente e versão
Fonte: GitHub atual, branch feature/nexus-meta-webhook-http-probe-20261021,
SHA d74c1ca5799f0d788c6a2b5f5ff10f282f723c85. Checkout parcial dos módulos e
testes necessários obtido por SHA, sem reutilizar backup histórico.
Simulador FamilyClinicPilot/TwoTesterBookingLab em memória; Python unittest.
socket.socket.connect bloqueado nos oito testes novos.
Não exercita entrada WSGI/HMAC, PostgreSQL, OAuth, Google Calendar ou Meta.
Não mede persistência após reinício nem isolamento multiclínica.
As identidades e horários são fictícios, definidos pelo simulador.

## Execução reproduzível
Na raiz nexus_integrado:

```sh
python -m unittest discover -s tests -p test_family_pilot_lab.py -v
python -m unittest discover -s tests -p test_two_tester_booking_lab.py -v
python -m unittest discover -s tests -p test_morpheus_operational_scenario_a.py -v
```

13 testes existentes: PASSOU, 13/13.
8 testes novos: 6 métodos aprovados, 2 métodos com falhas; o teste de exames
contém quatro subcasos falhos. Execução combinada local: 21 testes, cinco
registros de falha (quatro subcasos de exames e um de menu desatualizado).
As falhas permanecem explícitas: sem skip, expectedFailure ou afrouxamento
do aceite. PR deve permanecer rascunho até a correção da implementação.
A suíte completa do repositório possui falhas anteriores documentadas no #39.

## Matriz de evidência para #47/#48
| Etapa | Resultado nesta execução | Evidência e limite |
|---|---|---|
| WhatsApp assinado e commit durável | NÃO EXECUTADO | Usa chamadas Python e IDs sintéticos, sem HMAC/PG |
| Briefing com motivo, tipo e nomes de exames | PASSOU no caso completo; FALHOU no negativo | Resposta de presença aceita indevidamente como nome de exame |
| Disponibilidade | PASSOU somente lista fictícia | Usa FICTITIOUS_SLOTS; nenhuma consulta Google |
| Oferta e seleção | PASSOU no caso estável; FALHOU após concorrente | Número antigo muda de significado |
| Confirmação e revalidação | PASSOU no simulador | Sem reserva ao selecionar ou responder sim/ok; duas confirmações concorrentes têm um vencedor |
| Criação única | PASSOU somente reserva em memória | Replay idêntico retorna mesmo resultado, novo CONFIRMAR não duplica; zero eventos Google |
| Resumo ao médico | PASSOU somente consulta local | Briefing do horário confirmado coincide com o coletado; paciente não lê visão médica; nenhuma mensagem enviada |
| Remarcação e cancelamento (B/C) | NÃO EXECUTADO | Não inferir cobertura a partir do cenário A |
| Falhas (D) | PARCIAL | Corrida, replay, colisão de ID e acesso de paciente testados; timeout de API/reinício/tenant/OAuth não executados |
| Autorização real/segurança do piloto | NÃO VALIDADO E2E | Sem tokens, segredos ou participantes reais |

Nenhuma linha equivale a liberar os gates reais da #47.

## Falha 1 — briefing sem descrição dos exames
Reprodução: begin → motivo fictício → 1 (primeira consulta) → 1 (possui exames)
→ responder sim, tenho, nao sei ou 1 à pergunta de quais exames.
Esperado: solicitar descrição ou encaminhar o caso, sem tratar essas respostas
como nomes válidos de exame.
Observado: choose_slot, com briefing concluído.
Origem inspecionada: whatsapp_briefing_lab.advance_briefing, fase quais_exames,
valida somente quantidade/tamanho. Quatro casos mínimos no teste novo.
Não houve alteração nesse módulo nesta frente.

## Falha 2 — número de opção muda após outra reserva
Reprodução: A e B recebem o mesmo menu (1 = SEG 09:00); A escolhe 1 e confirma;
B responde 1 ao menu que recebeu.
Esperado: preservar a identidade da vaga escolhida ou rejeitar/atualizar o menu.
Observado: awaiting_confirmation para SEG 10:30. O código recalcula a lista de
vagas livres no momento da resposta e reaplica o índice antigo.
Não é prova de reserva silenciosa: ainda existe confirmação posterior com o
novo horário. É uma divergência entre a opção oferecida e a seleção interpretada.
Correção sugerida à frente técnica: vincular opções à versão do menu e ao slot
estável da sessão; revalidar disponibilidade sem reinterpretar o número.
Origem: two_tester_booking_lab._advance, fase choice. Não modificado aqui.

## Estado externo reconferido
HEAD e deploy Render permanecem d74c1ca; deploy dep-dbd9ltvb9u1s738tnr30
registrado live. Logs privados de 23/10 04:00 UTC mostram healthz 200,
conexão DB e tabelas, oito mensagens sandbox, um sent e um delivered.
Agregados não correlacionam a resposta; nenhum ensaio de provedor realizado.
OAuth/PG da Skynet continua reservado conforme #46; o pacote local reportado
pela Skynet não foi publicado nem verificado por esta execução.
PR #39 e ledger #41 preservados.

## Próximo passo
Corrigir os dois casos na frente técnica designada e reexecutar estes testes;
avançar B/C e testes independentes de retomada/isolamento com módulos duráveis
existentes. Somente após handoff versionado validar a composição OAuth/PG.

## Continuação B/C/D — 23/10/2026, rodada das 02:30 (São Paulo)

Esta seção atualiza os itens B/C/reinício/isolamento marcados NÃO EXECUTADO
na rodada A acima. Não altera o resultado vermelho dos testes de briefing/menu.

Fonte de execução: PR #59 em 3bed1a7146990ea0bab74c1c70c36eae298434a7;
runtime da base d74c1ca intacto. 23 arquivos-fonte necessários obtidos desse
SHA (dependências locais e quatro módulos de testes existentes).

### Resultado
- 216 testes existentes de BookingBridge, AdvanceBridge, CancelBridge e
  CalendarSaga: PASSOU.
- Seis novos testes independentes em test_morpheus_durable_scenarios.py:
  PASSOU (6/6).
- Suíte local combinada desses cinco módulos: 222 testes aprovados.
- Não inclui os testes A deliberadamente vermelhos nem representa a suíte
  completa do repositório. CI completa deve ser consultada no PR por SHA.

### Reprodução
Na raiz nexus_integrado:
```sh
python -m unittest discover -s tests -p test_morpheus_durable_scenarios.py -v
python -m unittest discover -s tests -p test_booking_bridge.py -q
python -m unittest discover -s tests -p test_advance_bridge.py -q
python -m unittest discover -s tests -p test_cancel_bridge.py -q
python -m unittest discover -s tests -p test_calendar_saga.py -q
```

### Evidências por cenário
| Cenário | Resultado | Evidência observada |
|---|---|---|
| B → C, criar/remarcar/cancelar | PASSOU no mock durável | Criação em s3, mudança para s0 mantendo um evento, cancelamento deixa zero eventos; revisões 1→2→3; replay não incrementa revisão |
| Retomada em processos distintos | PASSOU em SQLite | Subprocessos Python independentes reabrem os mesmos três arquivos; repetem remarcação/cancelamento sem duplicar efeitos |
| Queda após gravação do mock na remarcação | PASSOU | Agenda local mantém s3 e operação pending_external até reconciliação; outro processo confirma s0 sem nova revisão |
| Queda após cancelamento no mock | PASSOU | Vaga permanece indisponível localmente até reconciliação; depois é liberada uma vez |
| Resposta perdida depois de gravar | PASSOU | O mock aplica a mudança e lança TimeoutError; não há confirmação local antecipada; retomada reutiliza idempotência do mock e preserva uma única revisão |
| Clínica incorreta | PASSOU nesse caminho | Outra clínica não inicia cancelamento do booking e não encontra/processa/recupera a solicitação da primeira; mock fica inalterado |
| Corrida remarcar × cancelar | PASSOU | Duas threads disputam a mesma reserva: somente uma operação é preparada; a outra é rejeitada; vencedor é concluído em outro processo |

São arquivos SQLite reais, com transações e novos processos; o provedor continua
SQLiteMockCalendar. O teste de timeout depende da idempotência implementada nesse
mock, não prova suporte equivalente no Google. A corrida usa duas threads locais
e não comprova concorrência distribuída/PostgreSQL. Não houve conversa WhatsApp,
OAuth, evento Google, mensagem ao médico ou alteração no banco Render.
A remarcação testada é antecipação para s0; remarcação genérica para horário
posterior e cancelamento por paciente autenticado não foram demonstrados por
estes testes de bridges. A validação de clínica não substitui toda a autorização
HTTP nem cobre vazamento de dados em todas as camadas.

### Próximo passo atualizado
Manter os dois casos de aceite A como falhas abertas; reexecutar quando a frente
técnica fornecer correções. Após handoff OAuth/PG versionado, executar estes
cenários contra a composição de teste autorizada. Permanecem pendentes HMAC
até commit PG, resposta correlacionada/recibo e operações Google reais.
Nenhum arquivo runtime/OAuth/PG foi alterado; só testes e este relatório.
