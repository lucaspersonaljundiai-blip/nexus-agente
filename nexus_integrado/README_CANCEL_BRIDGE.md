# NEXUS — Cancelamento protegido (somente simulação)

## Funcionalidade

O módulo `nexus_adaptacao/cancel_bridge.py` garante que um cancelamento **não disponibilize a vaga** no banco local até que o calendário simulado tenha sido cancelado e sua confirmação tenha sido verificada.

- `stage(booking_id, request_id, now=...)`: verifica vínculo anterior comprovado, ocupação e versão do evento, cria intenção imutável e marca consulta como `pending_cancel`. **Não** cancela evento externo nem gera oferta.
- `process(request_id)`: envia cancelamento idempotente ao provedor SQLite fictício via `CalendarSaga`; verifica o espelho do evento e só então grava, em **uma transação local**, a consulta como `cancelled`, a vaga liberada na cascata e a conclusão da operação.
- `status(request_id)` e `recover(limit=100)`: verificam/retomam solicitações após interrupções. Resultados ambíguos ou divergentes ficam `review_required`.
- `SchedulingService` aceita **opcionalmente** `cancel_bridge=CancelBridge(...)`, e ações internas `cancel_reserve`, `cancel_finish`, `cancel_status`, `cancel_recover`, disponíveis exclusivamente a `operator`/`clinic_admin` da clínica correta.
- Ações legadas `click` e `cancel` locais são bloqueadas quando qualquer ponte protegida é habilitada.
- A verificação `inspect_agenda()` detecta pedidos de cancelamento inconsistentes e `pending_cancel` sem pedido persistido; devolve somente contagens, sem dados identificáveis.

## Demonstração

Use Python 3.11+ (testado no ambiente Python 3.13):

```bash
cd nexus_integrado
python demo_cancel_bridge.py
python -m unittest discover -s tests -q
python -m unittest teste_motor teste_conecta teste_operacao teste_agenda_google teste_monitor_agenda teste_integracao_v07 teste_sincronizacao_v08 teste_google_v09 teste_resiliencia -q
```

A demonstração usa apenas dados e banco temporários, e simula uma queda de conexão após um cancelamento externo. Após reiniciar o provedor fictício, retoma a operação e confirma um novo agendamento na vaga liberada.

## Limitações de segurança

1. Usa **SQLiteMockCalendar** e **CalendarSaga**. Não é um adaptador do Google Agenda e não possui OAuth de produção, webhook, hospedagem ou envio WhatsApp.
2. Uma gravação em um provedor externo e a transação local nunca são atomicamente a mesma operação. A verificação antes da conclusão local **não** impede alterações externas que aconteçam após a leitura. Implantação real precisa de verificações, reconciliação e controle de concorrência específicos do Google.
3. Alterações de profissional, unidade, duração e eventos sem vínculo comprovado permanecem bloqueadas.
4. Solicitações `review_required` **não** são corrigidas automaticamente. Demandam análise autorizada e reconciliação antes da disponibilização da vaga.
5. O sistema ainda **não está aprovado para operar com dados reais de pacientes**; são necessários controles LGPD, consentimentos, autenticação, auditoria, hospedagem segura, monitoramento e testes de integração autorizados.
6. O NÁUTILOS é independente e não foi modificado.
