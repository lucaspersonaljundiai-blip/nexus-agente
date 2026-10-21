# Assistente NEXUS — Saga durável de duas gravações (somente simulação)

**Este módulo não usa Google Calendar real, WhatsApp, contatos ou pacientes.** Não o exponha à internet ou conecte a uma clínica real. Nenhuma confirmação no simulador autoriza considerar um horário real reservado.

## Para que serve

Ao criar ou alterar uma consulta em um calendário externo e registrar o resultado no banco local, são feitas **duas gravações independentes**. Se a aplicação cair entre elas, a agenda externa pode ter sido alterada, embora o banco do NEXUS não saiba. Um novo comando com uma chave diferente pode duplicar consultas.

O módulo `nexus_adaptacao/calendar_saga.py` demonstra como reduzir esse risco **com um provedor fictício que oferece idempotência persistente**. Ele usa duas bases SQLite diferentes: uma para o registro local das intenções e outra para imitar o serviço de calendário.

## Estados e recuperação

1. `pending` — intenção imutável e bloqueio local gravados **antes** da chamada externa.
2. `external_applied` — o provedor fictício confirmou a escrita; recibo salvo no banco do NEXUS.
3. `committed` — releitura externa confere com o recibo, e atualização do espelho local + liberação do bloqueio foram gravadas **na mesma transação local**.
4. `review_required` — divergência detectada, versão externa recusada ou estado local impossível; **não** faz alterações automáticas adicionais. O bloqueio permanece até revisão manual em uma futura interface operacional.

Falhas simuláveis: após registrar intenção, após commit externo mas antes de registrar recibo, após recibo e durante a transação de atualização local. A retomada é explícita via `CalendarSaga.recover(clinic_id)` ou `process` e nunca é uma execução 24h em segundo plano.

Na retomada, a operação usa a **mesma chave de idempotência** associada a `(clinica, request_id)`; se o provedor fictício já aplicou a escrita, ele devolve o recibo anterior sem repetir a gravação. Antes do commit local, o motor relê o evento externo e recusa um recibo antigo se o evento tiver mudado, desaparecido ou sido cancelado. A intenção original não pode ser reescrita com o mesmo ID.

## Executar

Na pasta `nexus_integrado`, com Python 3.11+:

```bash
python run_tests.py
python -m unittest tests.test_calendar_saga -q
python demo_calendar_saga.py
```

A demonstração usa arquivos temporários, calendário e identidades fictícios. As suítes separadas testam o motor histórico e os novos módulos; a primeira execução deverá informar 231 testes históricos e 709 atuais (**940 no total**).

## Limitações que impedem produção

- A escrita externa é feita pelo `SQLiteMockCalendar`; não há adaptador Google de escrita, OAuth, ETag real, eventos recorrentes, webhook, confirmação bidirecional nem fila operacional hospedada.
- **Uma leitura seguida de um commit local não é atômica com a agenda externa.** Mesmo uma releitura pode ficar obsoleta logo depois. Requer reconciliação periódica, bloqueios operacionais, políticas de compensação, verificação final no serviço real e intervenção humana. O Google não garante necessariamente a mesma idempotência/CAS do mock.
- Este espelho da saga é **separado** da `DurableAgenda` local usada nos fluxos de consultas. Ainda falta a integração transacional segura com o motor de agendamento, a máquina de autorização, o painel clínico e os canais reais. Por isso, não se deve afirmar que consultas reais estão confirmadas.
- Não há automatismo de `review_required` para `committed`: nunca limpar um bloqueio ou cancelar evento externo sem decisão humana e trilha de auditoria.
- Faltam isolamento de autenticação do serviço, criptografia/gestão de segredos, backups, monitoramento, LGPD e testes de produção. A API real nunca deve reutilizar os IDs ou o banco fictício.

**Próxima prioridade:** integrar a saga ao serviço de agendamento sob política de confirmação pendente, testar uma API real **somente em calendário de teste** após autorização e construir fluxo de resolução operacional de divergências.
