# NEXUS — Etapa de respostas de botão no WhatsApp simulado

Data: 20/10/2026. Ambiente local, totalmente fictício.

## Resultado da etapa

**26 novos testes aprovados** em `tests/test_whatsapp_replies.py`, sem alterar o motor anterior; verificação dirigida de compatibilidade: `test_whatsapp_sandbox.py` 21, `test_booking_bridge.py` 54 e `test_advance_bridge.py` 52. **153 testes selecionados passaram** no ambiente desta etapa (26 + 21 + 54 + 52).

Os **1.231 testes** foram aprovados e documentados no pacote base anterior. A soma de cobertura histórica documentada e testes novos é **1.257**, mas isso **não significa uma execução única e completa de 1.257 testes nesta etapa**.

Implementado: vínculo explícito do remetente de teste à oferta, ID opaco de botão vinculado a mensagem/clinica/slot, validação de assinatura HMAC, isolamento por clínica/canal, rejeição de cópia/alteração/expiração, deduplicação e concorrência cross-thread e cross-process. Persistência de intenção, **não de consulta**, após revalidação da agenda SQLite de teste. Sem envio de mensagens nem escrita Google.

Teste antigo corrigido: a alteração de assinatura inválida usada na asserção podia ser idêntica à original quando o hash terminava em `0`. Agora troca o caractere por outro garantidamente diferente; não houve afrouxamento da validação de HMAC.

### Resultado da demonstração

- Oferta e entrega: somente simulação local;
- Primeiro clique: `awaiting_explicit_confirmation`;
- Reentrega da mesma mensagem: `recorded_previously`;
- Consulta original: inalterada;
- Consultas efetivamente confirmadas pelo clique: **zero**;
- WhatsApp real enviado: **zero**;
- Google Agenda alterado: **zero**.

### Próximo passo técnico

Conectar `WhatsAppReplySandbox` ao controlador de confirmação explícita **somente no ambiente local**, referenciando a seleção já salva e as pontes de agendamento/antecipação protegidas. Antes de qualquer migração real: integração oficial com Meta/Google, verificação do remetente real, consentimento, testes de falha e revisão da segurança/LGPD. Não colocar em produção.

NÁUTILOS não foi modificado.
