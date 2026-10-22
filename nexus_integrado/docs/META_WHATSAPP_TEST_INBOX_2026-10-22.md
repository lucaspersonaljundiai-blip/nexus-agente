# NEXUS — webhook Meta, receptor de laboratório (22/10/2026)

## Fatos verificados
- Aplicativo Meta "Assistente NEXUS" criado pelo operador.
- Meta Phone Number ID de TESTE: `1368227223044885`.
- WhatsApp Business Account ID: `3490306064464716`.
- Webhook de laboratório: `https://nexus-whatsapp-webhook-probe.onrender.com/webhooks/whatsapp`.
- Meta concluiu GET challenge com HTTP 200 em 22/10/2026, 03:53:19 UTC.
- A assinatura do evento `messages` NÃO deve ser ativada até o preflight autorizado.

## Infraestrutura criada, sem contratação paga
- Render serviço Web Free: `srv-dbcne4tg1s2s73dt5ph0`, separado do demo.
- Render Postgres FREE de laboratório: `dpg-dbcp0h7avr4c73ctspb0-a`,
  região Virginia, expira em **21/11/2026, 04:25:40 UTC**.
- Render Free Postgres NÃO TEM BACKUP, limita armazenamento a 1 GB e expira após
  30 dias. É inadequado para produção e não deve conter dados reais de pacientes.

## Implementação
- `meta_webhook_wsgi.py`: GET verificação preservado; POST segue 503 por padrão.
- `meta_test_pg_inbox.py`: recebe SOMENTE o texto literal `NEXUS TESTE`
  enviado ao número de teste da Meta ou eventos técnicos de status.
- Antes de processar, o limite HTTP exige HMAC-SHA256 válido sobre bytes exatos,
  JSON não ambíguo, mapeamento para clínica única e número de teste.
- Transação Postgres persiste apenas clinic_id, HMACs irreversíveis com chave
  independente para IDs e remetentes, tipo e status técnico, timestamps.
- Nenhum texto, número do remetente em claro, contato, anexo, paciente,
  agendamento, mensagem de saída ou IA são salvos/processados.
- Reenvios com mesma identidade são idempotentes; colisão de identidade aborta
  a transação; falha de banco NÃO produz HTTP 200.
- O recebimento de laboratório só é ligado se TODAS as condições forem cumpridas:
  `NEXUS_META_SANDBOX_ACK=1`,
  `NEXUS_META_TEST_PHONE_NUMBER_ID=1368227223044885`,
  `NEXUS_META_CLINIC_PHONE_IDS_JSON` com APENAS a clínica de testes,
  `NEXUS_META_APP_SECRET` (na Render, NUNCA no chat),
  `NEXUS_META_POSTGRES_DSN` (Internal Database URL, NUNCA no chat),
  `NEXUS_META_EVENT_DIGEST_KEY` (32+ bytes, na Render),
  `NEXUS_META_ALLOWED_TEST_SENDER` (número único, somente dígitos ASCII
  internacionais, do remetente de teste aprovado; configurar diretamente na
  Render, nunca em código ou documentação).
- O flag `NEXUS_META_SANDBOX_ACK` deve permanecer `0` até preflight e confirmação
  de que o usuário enviará APENAS "NEXUS TESTE" de sua conta de teste.
- Não habilitar `messages` do aplicativo antes do endpoint durável estar pronto.
- O banco de dados de laboratório não pode ser reutilizado para dados clínicos.

## Portão para testes reais
1. Confirmar deploy `live` no Render.
2. Configurar `NEXUS_META_APP_SECRET` e `NEXUS_META_POSTGRES_DSN` diretamente
   no painel Render, sem compartilhar segredos em chats, screenshots ou logs.
3. Testar assinatura forjada (403), mensagem diferente (400), ausência DB (503),
   reenvio idempotente e gravação de `NEXUS TESTE` (200).
4. Só com o teste sintético aprovado, habilitar flag de laboratório e pedir ao
   usuário para assinar evento `messages` na Meta e enviar exclusivamente
   `NEXUS TESTE` ao número de teste.
5. Usar consulta SQL somente de contagens técnicas para confirmar recebimento.
6. Desligar flag e desassinar depois do ensaio. Não enviar respostas reais até
   integração de saída controlada e autorizada separadamente.

## Não concluído
- Nenhuma mensagem de WhatsApp recebida em POST foi comprovada.
- Resposta pelo WhatsApp não implementada/ativada.
- Não há armazenamento de conversas de pacientes, consentimento LGPD, retenção,
  autorização, backups ou monitoramento de produção.

## Reforço de isolamento — 22/10/2026 (branch isolada, NÃO implantada)
- O receptor de laboratório exige `NEXUS_META_ALLOWED_TEST_SENDER` com
  exatamente um remetente de teste previamente aprovado.
- Mensagens de outros remetentes retornam HTTP 403 **antes** de qualquer acesso
  ao banco. Configuração ausente/inválida retorna HTTP 503 (não reconhece evento).
- O cabeçalho Meta é autenticado por HMAC antes de verificar o remetente; somente
  texto literal `NEXUS TESTE` é processado. Nenhuma resposta é enviada.
- Esta proteção está numa branch de revisão separada; o serviço Render atual
  mantém a branch anterior e **não recebeu este código automaticamente**.
- Quando houver autorização para teste real, trocar credenciais vazadas,
  conferir todos os segredos na Render, fazer deploy controlado desta branch e
  provar os casos de erro sem ativar atendimento de pacientes.
