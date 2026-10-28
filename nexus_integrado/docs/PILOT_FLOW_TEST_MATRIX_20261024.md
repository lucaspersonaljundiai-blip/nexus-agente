# Matriz do teste de fluxo NEXUS

24/10/2026. `LOCAL APROVADO` significa somente o escopo offline da evidência indicada. O log histórico de base é [verification.log](evidence/pilot-flow-20261024/verification.log); a rodada atual tem [173 testes selecionados](evidence/patient-request-gate-20261024/verification.log). Não são execuções cumulativas nem aprovação integral de todos os casos abaixo no HEAD. `PENDENTE EXTERNO` impede usar a linha como prova de piloto integrado. Toda rodada humana precisa de ID, responsável e evidência; nenhum destinatário está contratado/configurado por este documento.

| ID | Estímulo | Resultado obrigatório | Evidência/localização | Estado |
|---|---|---|---|---|
| F01 | Ana cancela H1 | Cancelamento protegido libera H1 uma vez | `pilot_flow_scenario.run`, `test_cancel_bridge.py` | LOCAL APROVADO |
| F02 | Bruno aceita H1 | H2 permanece ocupado até commit protegido; depois libera | `test_advance_bridge.test_34_old_slot_not_freed_until_local_confirmed` | LOCAL APROVADO |
| F03 | Carla aceita H2 | Mantém a profundidade 1 → 2; não reinicia cadeia | `test_crash_after_provider_commit_preserves_second_move_lineage` | LOCAL APROVADO |
| F04 | Diego aceita H3 na profundidade 2 | Novo agendamento permitido; sem terceira antecipação | Cenário principal; `test_golden_flow_records_recovery_without_inventing_revenue` | LOCAL APROVADO |
| F05 | Pessoa da espera aceita diretamente H1 | Preenche H1 sem mover Bruno ou Carla | `test_eligible_waitlist_fills_directly_without_moving_booked_patients` | LOCAL APROVADO |
| F06 | Bruno recusa | Original preservado; não insistir na mesma oferta | `test_decline_preserves_original_and_does_not_contact_same_candidate_again` | LOCAL APROVADO |
| F07 | Bruno fica em silêncio e aceita após 5 min | Oferta expirada rejeitada; original preservado | `test_silence_expires_and_late_acceptance_cannot_move_patient` | Ver evidência de 28/10: `offer-expiry-20261028` |
| F08 | Autorização de contato retirada depois da oferta | Não prosseguir com oferta pendente | `test_withdrawn_contact_permission_blocks_pending_offer` | LOCAL APROVADO |
| F09 | Mesma consulta já antecipada; aparece horário melhor | Nova antecipação automática bloqueada após restart/replay | `test_one_automatic_move_per_booking_survives_restart_and_replay` | LOCAL APROVADO |
| F10 | Paciente pede nova alteração após antecipação | Pedido próprio distinto; contador automático não zera | `test_18_second_automatic_advance_blocked_but_patient_request_allowed` | LOCAL APROVADO (antecipar protegido) |
| F11 | Paciente pede adiamento | Bridge aceita no mesmo profissional/unidade/serviço; protege original/destino até commit e preserva contador automático | `test_patient_postponement.py`: 12 casos; evidência em `patient-postponement-20261024/` | LOCAL PROTEGIDO APROVADO; EXTERNO PENDENTE |
| F12 | Mesmo paciente faz outra consulta posteriormente | Limite ligado à consulta anterior não bloqueia a nova | `test_new_booking_for_same_patient_does_not_inherit_previous_booking_limit` | LOCAL APROVADO |
| F13 | Terceiro paciente agendado aceita vaga da cadeia | Não deslocar; pode terminar com vaga livre | `test_third_booked_patient_is_not_moved_when_no_waiter_is_eligible` | LOCAL APROVADO |
| F14 | Escolha de vaga que não estava no convite | Rejeitar; convite automático não ramifica | `test_single_slot_invitation_does_not_branch` | LOCAL APROVADO |
| F15 | Reinício antes/depois da escrita/recibo/commit | Retomar mesma operação sem duplicar efeitos | `test_advance_bridge.py`, `test_booking_bridge.py`, `test_cancel_bridge.py` | LOCAL APROVADO |
| F16 | Contador muda entre aceite e execução | Revisão, sem nova escrita; preserva bloqueio | `test_policy_changed_after_staging_requires_review_without_new_write` | LOCAL APROVADO |
| F17 | Política muda durante escrita do provedor | Sem confirmação local falsa nem vaga liberada | `test_policy_change_during_provider_write_cannot_claim_local_confirmation` | LOCAL APROVADO |
| F18 | Duas respostas/cliques concorrentes | Uma alteração efetiva; demais retornam resultado/rejeição coerente | `test_20_replay_concurrent`, suites de booking/cascade | LOCAL APROVADO (SQLite) |
| F19 | Secretaria ocupa/edita horário durante fluxo | Revalidar; não sobrepor nem sobrescrever versão concorrente | `test_10_external_conflict_marks_review_preserves_booking` (mock) | LOCAL APROVADO; PROVEDOR REAL PENDENTE |
| F20 | Outro profissional/unidade/serviço/duração/recurso | Bloquear incompatibilidade e preservar consulta | `test_rules.py`, `test_39_no_advance_to_different_unit_or_provider` | LOCAL APROVADO |
| F21 | Serviço exige aprovação clínica humana | Não disponibilizar como alteração automática | `test_25_approval_required`, `test_50_options_do_not_offer_approval_needed` | LOCAL APROVADO |
| F22 | Usuário de outra clínica ou somente leitura | Não visualizar/alterar operação protegida indevida | `test_19_other_clinic_cannot_view_request`, `test_46_service_viewer_denied`, `test_47_service_other_clinic_denied` | LOCAL APROVADO |
| F23 | Estado legado sem campo de origem | Carregar como automático; histórico continua contando | `test_legacy_offer_defaults_to_nexus_and_legacy_audit_still_enforces_limit` | LOCAL APROVADO |
| F24 | Menu criado por pedido do paciente | Não reutilizar como convite automático | `test_patient_menu_cannot_be_reused_as_automatic_cascade_offer` | LOCAL APROVADO |
| F25 | Falha/resultado incerto na entrega | Não inventar recibo; preservar rastreio e controlar repetição | `test_uncertain_delivery_recovery.py`, `test_outbox_retry_policy.py` | LOCAL APROVADO (transporte simulado) |
| F26 | Pausa operacional e recuperação | Operações respeitam pausa; revisão antes de continuar | `test_operational_safety.py` | LOCAL APROVADO |
| F27 | Confundir mudanças com receita | Duas mudanças não contam como duas novas consultas | `scenario.json`: 1 vaga recuperada, receita nula/não medida | LOCAL APROVADO |
| F28 | Reiniciar ou reutilizar worker depois de ativar prioridade | Espera compatível continua primeira, com isolamento por clínica e sem revogar oferta válida | `test_pilot_cascade_limits.py`: 8 casos preservados do commit `7416cd31` | LOCAL APROVADO |
| F29 | Worker antigo tenta reutilizar política de convite multivaga após ativação estrita por clínica | Opt-in `single_slot=1` sobrevive restart, restringe worker anterior e invalida convite amplo; legado sem opt-in preservado | `test_pilot_slot_policy_sqlite.py` (9/9 histórico), `test_pilot_single_slot_cascade.py` (8/8 executados na rodada atual de 173) | INTEGRAÇÃO LOCAL APROVADA; EXTERNO PENDENTE |
| F30 | Bruno tenta cancelar Ana; token trocado para outra ação/destino | Rejeitar sem consumir autorização nem alterar consulta; aprovação fictícia correta permite continuidade | `test_pilot_patient_request_gate.py`: 26/26, inclui cenário dos quatro papéis; custódia simulada | LOCAL APROVADO; IDENTIDADE REAL PENDENTE |
| F31 | Duas confirmações, reinício, token revogado ou falha no INSERT | Uso único e replay exato; revogação anterior bloqueia; rollback reverte autorização junto com staging | `test_pilot_patient_request_gate.py`; evidência `patient-request-gate-20261024/` | LOCAL APROVADO (SQLite) |
| E01 | Mensagem real de paciente autorizado no WhatsApp | Identidade, clínica e intenção corretas; correlação completa | Registrar IDs pseudonimizados + receipt; nunca token | PENDENTE EXTERNO |
| E02 | Nova conversa proativa fora da janela de atendimento | Template apropriado aprovado, opt-in e entrega testados | ID/status do template e evidência de entrega | PENDENTE EXTERNO |
| E03 | Google recebe alteração do NEXUS | Mesma consulta oficial alterada e relida; autorização correta | event ID/versão, request ID e leitura independente | PENDENTE EXTERNO |
| E04 | Sistema principal da clínica é diferente do Google | Resultado chega à origem sem duplicar nem voltar ao horário antigo | Registro no software oficial; contrato do adaptador | PENDENTE EXTERNO |
| E05 | Paciente responde “sim” a convite antigo/ambíguo | Vincular a oferta correta ou pedir esclarecimento | Transcrição de teste com duas ofertas em tempos diferentes | PENDENTE EXTERNO |
| E06 | Paciente tenta passar `initiator=patient` sem pedido autenticado | Servidor não aceita origem como autorização do cliente | Teste do adaptador final; campo interno não exposto | PENDENTE EXTERNO |
| E07 | Dentista acompanha cada mudança | Agenda e aviso corretos; nenhuma informação de outro paciente no canal errado | Identidade do responsável, timestamp e captura sem dados sensíveis | PENDENTE EXTERNO |
| E08 | Falha de mensagem depois de confirmar na origem | Consulta preservada; repetir só a notificação | Uma operação oficial; tentativas de entrega correlacionadas | PENDENTE EXTERNO |
| E09 | Reinício/concorrência no backend efetivo | Mesma garantia no PostgreSQL/serviço implantado | Teste isolado no commit implantado; SQLite não substitui | PENDENTE EXTERNO |
| E10 | Convite repetido após recusa/opt-out e replay que atravessa meia-noite local | Quota de tentativas automáticas por paciente/dia e oferta idempotente em SQLite; replay do dia anterior também consome quota do dia atual; consentimento/opt-out multicanal e envio real ainda exigem prova separada | `test_pilot_contact_policy_sqlite.py`: 13/13 e `test_pilot_contact_policy_outbox.py`: 8/8 executados na composição atual, dentro dos 173 testes | INTEGRAÇÃO LOCAL APROVADA; OPT-OUT MULTICANAL/PROVEDORES PENDENTES |
| E11 | Encerrar teste com escritas pendentes | Pausar, reconciliar, limpar apenas dados da rodada | Inventário de IDs e verificação final por responsável | PENDENTE EXTERNO |
| E12 | Medir benefício econômico e experiência | Comparecimento, receita recebida, tempo e satisfação medidos separadamente | Planilha/registro da rodada; base de comparação definida | PENDENTE DE PILOTO |

## Registro por rodada

Copiar este formulário para cada execução, sem preencher retrospectivamente com suposições:

- Rodada / data / fuso:
- Commit e configuração efetivamente executados:
- Ambiente e agenda oficial de teste:
- Papéis e identidades pseudonimizadas:
- Casos executados / casos bloqueados:
- Para cada caso: esperado, observado, horário inicial/final, evidência e intervenção humana:
- Falhas abertas, responsável funcional e ação para reproduzir:
- Resultado: aprovado local / aprovado integrado / reprovado / bloqueado:
- Estado final dos agendamentos e limpeza seletiva:

Uma linha externa só muda para aprovada com evidência da integração correspondente. Manter a distinção entre teste automatizado, ensaio de papéis e piloto com transporte real em todos os relatórios.
