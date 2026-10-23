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
