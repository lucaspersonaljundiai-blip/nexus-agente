# Procedimento de teste ao vivo: cancelar, remarcar, lembrete T−10 e evento no Calendar

**Estado em 02/12/2026.** Código no ar (commit f6c4ff0 ou posterior). Falta executar ao vivo. Este documento é o roteiro; quem executa precisa de autorização vigente do Lucas (ver "Antes de começar").

## Antes de começar (obrigatório)
1. **Receptor acordado e, de preferência, em plano que não dorme** (checklist, item 1). No plano gratuito, abrir a URL do receptor e esperar 1 minuto antes de cada mensagem.
2. **Autorização do Lucas, nesta sessão**, para: ligar as flags nativas, enviar mensagens reais ao número de teste, e a janela de escrita no Calendar. Autorizações antigas não valem.
3. Somente dados fictícios e o número de teste. Sessão protegida `v8s-solo-20261119-a` nunca entra.
4. Janela de autoridade: `NEXUS_V8_NATIVE_AUTHORITY_UNTIL` em UTC canônico (`+00:00`), no máximo 24 h à frente. Ao fim do teste, desligar as flags ou deixar expirar.
   Modo sem prazo (ordem do dono, 03/12): `NEXUS_V8_NATIVE_AUTHORITY_UNTIL=SEM_PRAZO` (texto exato, maiúsculas). Não expira; continuam valendo as sessões permitidas (só `v8s-` de teste, nunca a protegida), o vínculo de clínica/agenda/número, as flags `*_APPROVED` e a validade da credencial e da política do calendário. Número de clínica real só com ordem escrita do dono.

## Flags (receptor `nexus-v6-standby-teste` e worker `nexus-admin-terminal-temporario`)
`NEXUS_V8_NATIVE_SCHEMA_READY=YES`, `NEXUS_V8_NATIVE_AUTHORITY_UNTIL=<UTC>`, `NEXUS_V8_NATIVE_ALLOWED_SESSIONS_JSON=["<sessão do teste>"]`, `NEXUS_V8_BOOKING_CHANGES_ENABLED=YES`, `NEXUS_V8_NATIVE_CANCEL_APPROVED=YES`, `NEXUS_V8_NATIVE_RESCHEDULE_APPROVED=YES`.
Para o lembrete: `NEXUS_V8_BRIEFING_ENABLED=YES` e `NEXUS_V8_BRIEFING_DISPATCH_UNTIL=<UTC, não depois da autoridade>`.
Alterar com a ferramenta de variáveis do Render (mescla, não apaga as outras) e publicar pelo SHA exato. O banco não aceita conexão externa: consultas somente leitura pelo Web Shell do worker, com `default_transaction_read_only=on`.

## Item 2: cancelar
Pré-condição: a sessão está BOOKED com horário **futuro** (a consulta de 02/12 às 10:30 já passou; usar uma nova sessão, por exemplo `v8s-solo-20261203-a`, criada pelo fluxo normal, com o vínculo da sessão ajustado no receptor e no worker).
1. Lucas manda, em frase livre: "quero cancelar minha consulta".
2. Esperado: a NIA responde pedindo confirmação (nunca cancela sozinha). Lucas confirma pelo botão.
3. Esperado: evento removido do Calendar; mensagem final de cancelamento; consulta de status mostra CANCELADO.
4. Evidência (somente leitura): linhas em `v8_change_inbox`, `v8_change_operations` (fase APPLIED), `v8_change_events`, `v8_change_outbox`; `v8_booking_current` com `active=false`.

## Item 3: remarcar
1. Lucas manda: "preciso remarcar" (ou outra frase livre).
2. Esperado: até 3 horários completos; Lucas escolhe um; confirma; o profissional (também Lucas, no teste) aprova. Cada passo exige ação distinta.
3. Esperado: o mesmo evento muda de horário (PATCH), sem duplicar; mensagem final com o novo horário.
4. Evidência: operação em APPLIED, `booking_revision` +1 em `v8_booking_current`, e **um único** evento ativo no Calendar.

## Item 4: lembrete T−10
Pré-condição: consulta futura com início **pelo menos 25 minutos** à frente, flags de lembrete ligadas, janela do profissional (24 h desde a última mensagem dele) aberta.
1. Marcar a consulta pelo fluxo normal.
2. Esperado: o lembrete fica PENDING (não NOT_SCHEDULED) e é enviado 10 minutos antes do início, uma única vez; recibo autenticado registra DELIVERED.
3. Evidência: linha em `v8_session_briefings` e entrega em `v8_session_briefing_deliveries`; a mensagem chega ao profissional com a imagem da NIA.
4. Se remarcar, o lembrete antigo não pode sair e o novo é agendado para o novo horário.

## Item 5: evento no Google Calendar
Lucas abre o evento no Google Calendar e confere título, horário e profissional contra `v8_booking_current`. Registrar PASS/FAIL na issue #46.

## Depois do teste
Desligar as flags (ou deixar expirar), conferir `V8_SESSION_*` nos logs do worker, e registrar na issue #46 no formato AGENTE | ESCOPO ASSUMIDO | EVIDÊNCIAS | BLOQUEIOS | PRÓXIMO PASSO, com PASS, FAIL, BLOQUEADO ou NÃO TESTADO por item.
