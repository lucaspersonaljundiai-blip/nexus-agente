# NEXUS — Vagas recuperadas concorrentes e isolamento entre clínicas

**Data:** 21/10/2026. Escopo: candidato de pré-piloto **exclusivamente offline** no PR #25 (rascunho), sem merge na `main` nem deploy Render.

## Cenário de risco 1 — Uma vaga recuperada, vários pacientes

O fluxo completo exercitado pelos novos testes é: consulta fictícia confirmada → cancelamento confirmado no calendário SQLite → vaga liberada → duas pessoas distintas pedem a mesma opção → somente uma recebe o bloqueio durável → confirmação do vencedor ou recuperação depois de crash.

- `test_recovered_slot_concurrent_claims.py`: seis testes de votos sem bloqueio, disputa em threads com conexões independentes, recusa de segunda reserva enquanto a primeira depende do provedor, interrupção após commit fictício externo, recuperação de dois workers e proibição de reutilizar identidade de pedido para outro paciente.
- Um voto inicial não equivale a reserva, consulta concluída ou unidade faturável.
- A reserva pendente conserva bloqueio local e não anuncia consulta confirmada antes da reconciliação da saga simulada.
- A segunda escolha rejeitada não produz nova consulta, cobrança ou envio ao paciente.
- `BookingBridge`, `CancelBridge` e `CalendarSaga` já continham lógica de transação e idempotência; esta rodada acrescentou **cobertura de regressão ponta a ponta** sem mudar o fluxo comercial.

## Cenário de risco 2 — Identificadores de profissional repetidos entre clínicas

Na instância simulada, dois consultórios independentes podem cadastrar internamente o identificador `professional-1`. Antes, o provedor SQLite podia tratar esse texto idêntico como se representasse o *mesmo* profissional global e rejeitar um agendamento válido da segunda clínica.

Agora:

1. `SQLiteMockCalendar` mantém `mock_calendar_scopes(calendar_id,clinic_id)` no mesmo banco do simulador.
2. `CalendarSaga.process` envia o `clinic_id` do comando imutável ao mock; a escrita associa a agenda fictícia à clínica na mesma transação do evento.
3. Uma agenda que já pertence à clínica A rejeita tentativas explícitas de gravação como clínica B, **inclusive replay**.
4. Um profissional com o mesmo identificador em clínicas diferentes **não causa colisão falsa** se ambas as agendas estão vinculadas explicitamente a clínicas distintas.
5. Duas agendas da **mesma clínica**, com o mesmo profissional e períodos sobrepostos, continuam em conflito. Também são mantidos CAS, comparação de versões e intervalo original de cancelamento.
6. Eventos antigos sem vínculo comprovado entre calendário e clínica **não** são automaticamente adotados; continuam provocando conflitos conservadores e exigem revisão manual para atribuição de escopo.
7. Erros antes do commit desfazem tanto o evento quanto a nova associação de clínica ao calendário.

`test_mock_calendar_tenant_scopes.py`: oito testes de clínicas distintas, colisões na mesma clínica, tentativas de troca de titularidade, crash, persistência em reinício, evento legado não atribuído, replay e sagas de duas clínicas com mesmo ID de pedido.

## Relação com as seis frentes

1. **Segurança:** divisão dos identificadores por tenant e bloqueios idempotentes; sem acesso ao banco de uma clínica a partir de outra.
2. **Agenda e recuperação:** um único paciente vence a disputa por cada período livre no teste offline.
3. **Integrações:** o contrato de isolamento é **somente SQLite**; não implica que o Google ou a Meta ofereçam CAS transacional.
4. **Cobrança/custos:** seleção, tentativa rejeitada, cancelamento e confirmação pendente não são consultas realizadas nem pacientes faturáveis. Cobrança comercial segue **por clínica e paciente único efetivamente atendido**, com custo de mensagens tratado internamente.
5. **Captação:** demonstração pode exibir o mecanismo fictício, sem afirmar redução de faltas, faturamento ou conexão oficial.
6. **Paciente/profissional:** preservar escolha por clique, confirmação explícita, e briefing com **exatamente** motivo da consulta, primeira consulta ou retorno e exames/quais; dados de cadastro, histórico e observações em outras abas.

## Bloqueios ainda reais

**NÃO** é software liberado para clínicas. O isolamento demonstrado vale apenas para o simulador e para os IDs *internos* de cada clínica: não é garantia para profissionais compartilhados entre clínicas, recursos físicos compartilhados, múltiplos workers distribuídos, credenciais OAuth do NEXUS, webhooks oficiais Meta ou escrita Google Calendar. Para produção ainda faltam autenticação e autorização multi-tenant comprovadas, política para recursos compartilhados, armazenamento de segredos, tratamento LGPD, reconciliação externa, backups, observabilidade e piloto autorizado.

Sem mensagens enviadas, sem alteração em eventos de calendário reais, sem cobrança emitida e sem alterações no NÁUTILOS.

**Evidência:** conferir GitHub Actions do último commit no PR #25; sucesso de CI comprova somente a suíte offline executada.
