# Assistente NEXUS — confirmação explícita protegida (simulação)

**Versão aditiva sobre o pacote de 1.257 testes.** Não há integração com WhatsApp Cloud API real nem Google Agenda real. Não abrir a pacientes reais.

## Fluxo demonstrável

1. A `CascadeEngine` registra uma oferta apta na saída simulada. O `WhatsAppSandbox` marca **handoff fictício**; nada é enviado.
2. `WhatsAppReplySandbox.receive_button_fixture` valida HMAC, destinatário pseudônimo, mensagem original e botão oferecido; salva **somente a escolha**, sem consulta.
3. `WhatsAppConfirmationSandbox.prepare_prompt` valida nova consulta elegível, consentimento, oferta e hora; cria **prompt fictício** de confirmação explícita com validade de até 10 minutos. Não há envio.
4. Um **segundo clique separado**, assinado, é validado por `receive_confirmation_fixture`; a intenção fica persistida com identidade imutável.
5. `BookingBridge.request → stage → process` revalida a oferta e usa uma saga protegida para criar evento em `SQLiteMockCalendar`, um provedor de calendário *fictício*, e confirmar a consulta local só após verificar o espelho.
6. Duplicidade, reinício após gravação simulada, atraso, assinatura inválida, ausência de consentimento, conflito de calendário e mudança de opção não criam duas consultas nem confirmação indevida. Estado incerto mantém bloqueio ou revisão.

**Importante:** esta integração é deliberadamente limitada a **novos agendamentos**. Consultas existentes, antecipações e cancelamentos usam sagas específicas e não são tratados como novos agendamentos. O cenário usa apenas IDs `mock.*`, sem armazenar telefones, nomes, texto de atendimento, exames ou tokens externos. O segredo de teste não é persistido.

## Como testar

Na pasta `nexus_integrado`:

```bash
python demo_whatsapp_confirmation.py
python -m unittest discover -s tests -p 'test_whatsapp_confirmation.py' -q
```

O demonstrador e as 23 verificações novas passaram na preparação deste pacote. Também passaram 47 testes preexistentes de WhatsApp, 54 testes de BookingBridge, 44 de cascata, 19 de segurança operacional e 59 do calendário simulado (total de **246 verificações executadas nesta rodada**). **Não foi repetida a suíte integral**; portanto o marco acumulado de **1.280 testes** designa 1.257 do pacote de origem + 23 novos aprovados, não uma execução integral nova. Warnings históricos de conexões SQLite aparecem em execuções sem supressão de avisos e permanecem pendentes.

## Limitações antes de produção

- Transportar realmente o prompt de confirmação com Meta Cloud API, prova de entrega, consentimento e remetente vinculado a uma identidade de paciente (HMAC de webhook não autentica, por si só, identidade civil).
- Integrar Google Agenda em credenciais segregadas, reconciliar espelhos e impedir confirmação baseada só em snapshot ou versão fictícia. APIs externas não garantem transação distribuída com SQLite.
- Proteger operações externas em voo, observar limites e retentativas de provedor, múltiplos trabalhadores, credenciais, auditoria, backup, LGPD e desativação segura.
- Criar fluxo separado de segundo clique para **antecipações**, usando `AdvanceBridge` e preservando a consulta original até confirmar a alteração do evento real.

Este pacote é de **desenvolvimento offline**. O projeto NÁUTILOS não foi modificado.
