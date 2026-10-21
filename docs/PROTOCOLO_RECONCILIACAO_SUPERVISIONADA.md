# NEXUS — Protocolo de reconciliação supervisionada (piloto offline)

**Estado:** procedimento para *simulação local*, ainda **não habilitado para produção**. Não grava no Google Agenda, não conversa pelo WhatsApp, não libera horários e não envia dados de pacientes. O código está numa PR de revisão; nenhuma rota HTTP dessas ações foi publicada.

## Objetivo

Quando uma reserva, antecipação, cancelamento ou entrega de mensagem chegar ao estado durável \`review_required\`, o NEXUS **não pode assumir sucesso nem fracasso externo**. O administrador precisa investigar o resultado real em sistema independente e manter o caso bloqueado até existir um procedimento de resolução, aprovado separadamente.

Diferenciar três conceitos:

1. **Proteção local íntegra:** a vaga continua bloqueada / a reserva original foi preservada / o token de envio não está ativo. Isso é verificável no SQLite local.
2. **Comprovante simulado:** o diário de saga registrou ou não uma operação contra o mock. Não é comprovante da situação atual no Google ou na Meta.
3. **Verificação externa independente:** exige autenticação, vínculo inequívoco de calendário/evento/mensagem, leitura atual do provedor e revisão de divergências. **Ainda não é realizada automaticamente pelo NEXUS.**

## Rotina restrita ao administrador

As ações internas abaixo são executadas somente por \`SchedulingService.execute\` com credencial \`clinic_admin\`. São testadas diretamente, não expostas pelo servidor HTTP.

| Ação interna | Entrada | Efeito |
| --- | --- | --- |
| \`safety_review_queue\` | \`{}\` ou \`{"limit":30}\` | Lista referências opacas, por clínica, das operações em disputa |
| \`safety_review_evidence\` | \`{"case_ref":"nexus-case-..."}\` | Confere integridade das proteções locais e estado do diário simulado |
| \`safety_review_checklist\` | \`{"case_ref":"nexus-case-..."}\` | Mostra verificações declaradas, pendências e bloqueios restantes |
| \`safety_record_review_check\` | \`{"case_ref":"...","check_code":"...","review_acknowledged":true}\` | Grava imutavelmente uma declaração de verificação, data e identificador pseudonimizado do responsável |

Nos itens externos, \`safety_record_review_check\` também exige \`"evidence_sha256"\` com **64 caracteres hexadecimais minúsculos**. Trata-se de uma impressão digital de material que o administrador afirma ter analisado, **não de uma validação criptográfica da origem ou veracidade** da evidência. O arquivo comprobatório, qualquer conteúdo clínico e qualquer texto livre **não são guardados** no diário.

## Quais verificações existem

| Tipo de disputa | Códigos registrados |
| --- | --- |
| Nova reserva | \`local_hold_inspected\`, \`mock_journal_inspected\`, \`independent_calendar_evidence_recorded\` |
| Antecipação | \`original_booking_inspected\`, \`target_hold_inspected\`, \`independent_calendar_evidence_recorded\` |
| Cancelamento | \`original_booking_inspected\`, \`independent_calendar_evidence_recorded\` |
| Mensagem incerta | \`handoff_state_inspected\`, \`independent_delivery_evidence_recorded\` |

Cada verificação exige declaração explícita e é **imutável por caso e código**: repetir o mesmo registro é idempotente; apresentar impressão digital diferente não substitui o comprovante anterior. Uma correção real exigirá fluxo formal de auditoria ainda não implementado.

### Critérios de bloqueio

- Caso inexistente, de outra clínica, já encerrado ou com referência malformada: **recusar**.
- Perfil sem privilégio de administrador: **recusar**.
- Evidência externa sem impressão digital no formato exigido: **recusar o registro**.
- Códigos de verificação incompatíveis com o tipo de disputa: **recusar**.
- Checklist incompleta ou completa: **não confirmar nem cancelar consulta; não liberar bloqueio; não repetir mensagens**.
- Clínica suspensa com qualquer ocorrência \`review_required\`: **não reativar a operação**. O reconhecimento da análise por si só não é resolução.

Os campos \`checklist_recorded_complete\` e \`recorded_checks\` significam **somente que declarações foram registradas**. Os campos \`external_outcome_verified\`, \`provider_evidence_verified_by_nexus\`, \`dispute_resolved\`, \`automatic_retry_allowed\`, \`automatic_confirmation_allowed\` e \`automatic_slot_release_allowed\` permanecem **falsos**, mesmo quando todos os itens estiverem presentes.

## O que ainda falta para um procedimento real

Antes de criar uma ação de **resolução** ou liberar qualquer caso, exigir validação independente e autorização técnica:

- Identidade e permissões do provedor real confirmadas, com menor privilégio e segregação por clínica.
- Evento externo associado por identidade inequívoca e versão, **nunca por coincidência de horário**.
- Consulta recente ao Google Agenda ou comprovante confiável da Meta; identificar conflito, cancelamento, edição concorrente e falha de rede.
- Conferir histórico do diário local, ocupação de vagas, bloqueios e estado da reserva original.
- Registrar decisão fundamentada, responsável, carimbo de tempo, evidências externas e plano de compensação manual, respeitando a LGPD.
- Testar concorrência, reinício, reexecução, indisponibilidade externa e isolamento entre clínicas antes de qualquer escrita real.
- Aprovação humana e revisão independente de segurança; ativação explícita em ambiente controlado.

**Nenhuma rotina existente de checklist autoriza automaticamente essa etapa.** O fluxo presente é apenas uma trilha de auditoria e preparação.
