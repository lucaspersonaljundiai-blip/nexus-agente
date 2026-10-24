# Adiamento solicitado pelo paciente — incremento do piloto

24/10/2026. Falha reproduzida na base `6ebe42a385da4d4162d5553eeef92f099c32236f`. Composição final sobre `a2ec74f078529b49a216dfe30f7d16b994a29217`, preservando o teto persistido da cadeia, no PR #86.

O caminho protegido agora aceita um horário posterior quando a oferta foi criada por um **pedido explícito do paciente**, registrado pela aplicação confiável. Uma oferta automática do NEXUS continua podendo apenas antecipar. Profissional, unidade e serviço devem permanecer os mesmos; as demais verificações de elegibilidade continuam obrigatórias.

## Problema reproduzido e alteração

Na base, `create_patient_requested_offer()` retornava opções posteriores, mas `AdvanceBridge.stage()` recusava todas elas. O caso `test_patient_can_postpone_same_event_and_free_old_slot_after_commit` falhou antes da correção com `AdvanceRejected: Only an earlier slot with same provider/unit/service allowed`.

Foi ajustada a verificação temporal dentro do coordenador existente. O nome `AdvanceBridge` e a tabela permanecem por compatibilidade; não foi criado um segundo mecanismo de gravação ou cancelamento. O pedido usa o mesmo event ID, a mesma reserva local durável, a mesma saga e a mesma chave de idempotência. A vaga anterior só entra na fila depois do commit local que comprova a escrita no provedor **simulado**.

O histórico passa a registrar a liberação como `vaga_liberada_por_remarcacao_solicitada`, distinguindo-a de `vaga_liberada_por_antecipacao`. O adaptador do painel reconhece a vaga liberada para eventual preenchimento em cascata. O adiamento em si não cria nova consulta, não consome uma antecipação automática e não restaura um limite automático já utilizado.

## Ensaio reproduzível

Fixture sintética: paciente `p0` inicialmente em `s1`, com alternativas posteriores `s2`/`s3`, mesmo profissional, unidade e serviço. `p1` representa pessoa elegível na espera. Datas fixas de laboratório; não usar os horários como agenda de participantes reais.

1. Criar a consulta inicial pelo `BookingBridge` simulado.
2. Criar oferta interna após registrar o pedido do paciente; selecionar `s3`.
3. Executar `stage`: estado pendente, consulta local ainda em `s1`, reserva protegendo `s3`, nenhuma vaga liberada e nenhuma confirmação final.
4. Executar `process`: mover o mesmo evento, verificar resultado, atualizar consulta e registrar liberação de `s1` no mesmo commit SQLite.
5. Reabrir os componentes e repetir a operação: o resultado não cria outro evento nem outra liberação.
6. Oferecer `s1` a `p1`; após seu aceite e gravação protegida, contar **um novo agendamento**, não dois.

Se uma falha acontecer depois de o provedor efetuar a escrita, a agenda local antiga e a reserva são mecanismos de proteção. Não são prova de que o horário antigo ainda vigora no provedor. O fluxo permanece pendente/em revisão até reconciliação e não envia confirmação fictícia.

## Validação desta rodada

**12 testes novos aprovados. Seleção final de 245 testes em 8 módulos: zero falhas, erros ou skips.** A seleção verifica o caminho alterado e regressões de remarcação, cancelamento, workflow, painel, cascata e a persistência do teto incorporada na composição final. A primeira seleção passou em 236 casos; após a entrega concorrente, a verificação foi ampliada para 245. Não somar essas execuções sobrepostas. Também foi executado o cenário principal já existente, com resultado `passed_offline`.

```bash
cd nexus_integrado
python3 verify_pilot_flow.py \
  --report-dir /tmp/nexus-patient-postponement-review \
  --suite test_patient_postponement.py test_advance_bridge.py \
          test_cancel_bridge.py test_workflow.py test_dashboard.py \
          test_cascade.py test_pilot_flow_policy.py test_pilot_persistent_depth.py
```

O verificador aceita agora `--suite` para executar somente os módulos pertinentes. A seleção padrão também inclui os testes novos e os testes do painel. A suíte global não foi executada nesta rodada. Os 482 testes registrados anteriormente pertencem ao estado `6ebe42a`; não somar as duas execuções como se fossem testes distintos.

Evidências: [verification.json](evidence/patient-postponement-20261024/verification.json), [verification.log](evidence/patient-postponement-20261024/verification.log), [scenario.json](evidence/patient-postponement-20261024/scenario.json). O JSON relaciona SHA-256 dos arquivos efetivamente carregados; `base_commit` mantém a origem histórica comum da fixture, e esta seção identifica a base incremental exata.

| Cobertura nova | Resultado exigido |
|---|---|
| Adiamento pedido e aceito | Mesmo event ID; consulta muda uma vez |
| Preparação sem commit | Original e destino protegidos; sem vaga liberada |
| Menu automático corrompido contendo horário posterior | Adiamento recusado antes da escrita |
| Replay e processamento concorrente | Uma mudança e uma liberação |
| Reinício após escrita e após commit da saga | Recupera a mesma operação |
| Falha no registro da fila local | Rollback conjunto; reserva preservada; retomada possível |
| Conflito no provedor | Revisão; nenhum sucesso falso |
| Antecipação automática já utilizada | Pedido do paciente permitido; teto automático continua consumido |
| Dois pedidos próprios sucessivos | Vínculo do evento preservado; não contam como iniciativas automáticas |
| Cancelamento após adiamento | Cancela o evento e horário atuais |
| Preenchimento da vaga por outra pessoa | Uma nova consulta; adiamento não infla indicadores |

## Limites e próximo passo

- SQLite, provedor fictício e dados sintéticos. Zero mensagens reais, zero escritas Google/sistema clínico, nenhum deploy ou merge.
- `patient` ainda é origem definida por código confiável. Esta mudança **não autentica remetente de WhatsApp**, não permite ao cliente declarar sua própria autorização e não cria uma rota pública para isso.
- Antes de conectar o canal, o adaptador precisa vincular identidade, clínica, consulta, intenção e aceite exato, incluindo revalidação e idempotência. Responder a um convite automático não transforma sua origem em pedido do paciente.
- Trocar profissional, unidade ou serviço continua bloqueado neste coordenador. Avaliação humana e regras clínicas continuam aplicáveis.
- A persistência do teto da cadeia foi entregue em paralelo em `a2ec74f` e preservada integralmente nesta composição, incluindo seus nove testes. Este incremento não alterou `cascade.py`, o writer Google, OAuth, PostgreSQL ou infraestrutura.

Próxima parte independente: contrato e implementação do pedido autenticado, sem duplicar o owner/contratos das composições Google/PG existentes. Os portões externos da matriz principal permanecem pendentes.
