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

## Revisão de escopo dos recibos — 22/10/2026
- Os `statuses` da Meta só podem ser confirmados se `recipient_id`
  corresponder **exatamente** ao remetente de laboratório autorizado.
  Um recibo referente a outra pessoa ou sem `recipient_id` válido
  é recusado antes de abrir transação no banco.
- Um lote misto com recibo aprovado e não aprovado é rejeitado por completo.
  Não existe liberação parcial do lote, nem contato com pacientes.

## Incidente de registro de token de verificação — ação obrigatória antes do próximo teste
- Em inspeção somente leitura, foi identificada **ao menos uma** linha
  histórica de log de acesso em que a query string completa da verificação
  Meta aparecia. Portanto, trate o `NEXUS_META_VERIFY_TOKEN` usado ali como
  potencialmente comprometido. Nunca copie esse valor em documentos ou chat.
- O log de uma verificação posterior não expôs a query string; isso **não
  prova** que o logging do servidor inteiro foi corrigido.
- Antes de qualquer novo challenge na Meta: gerar novo token forte no
  gerenciador de segredos, substituir nas duas pontas da verificação,
  definir explicitamente formato de log do Gunicorn **sem query string**,
  validar nos logs com valores sintéticos e aplicar a política de retenção
  aplicável ao registro histórico. O formato padrão do Gunicorn contém
  `%(r)s` (linha inteira, potencialmente com query). Preferir apenas
  `%(m)s`, `%(U)s` (caminho sem query) e `%(s)s`; jamais
  `%(r)s`, `%(q)s` ou headers de autenticação.
- Configuração versionada e testada em `gunicorn_meta_lab_conf.py`
  com formato de acesso limitado a método, caminho SEM query e HTTP status.
  **O serviço Render atual ainda não usa necessariamente esse arquivo**.
  Na implantação isolada e revisada, adicionar
  `--config nexus_integrado/gunicorn_meta_lab_conf.py` ao comando Gunicorn
  antes de `--chdir nexus_integrado`; alternativamente, avaliar
  `GUNICORN_CMD_ARGS=--access-logformat '%(m)s %(U)s %(s)s'`.
  Confirmar o formato do log no processo real e no proxy, com tokens
  sintéticos; nunca imprimir um token real nem expor chaves por URL em logs.
- A leitura atual da instância Render identificou um usuário de banco
  diferente do que aparecia na string compartilhada antes: não presumir
  que aquela URL antiga funcione. Copiar **apenas** o Internal Database URL
  atualizado do banco de teste, depois da rotação, diretamente para a
  variável privada do serviço na Render. Não enviar ao chat.
- O DSN do banco já foi compartilhado em uma conversa anterior: girar
  a senha no painel privado do Render e atualizar `NEXUS_META_POSTGRES_DSN`
  antes de permitir `NEXUS_META_SANDBOX_ACK=1`. Nenhuma rotação
  deve ocorrer por mensagem em chat ou commit.
- **Estado atual:** apenas correções na branch/PR, sem alteração de
  ambiente, deploy, segredos, assinatura Meta ou envio de WhatsApp.

## Proteção de logs efetivamente aplicada ao Render — 22/10/2026
- No serviço isolado `nexus-whatsapp-webhook-probe`, foi configurado
  `GUNICORN_CMD_ARGS` com `--access-logfile -` e
  `--access-logformat '%(m)s %(U)s %(s)s'` (método/caminho/status, sem query).
- Em conjunto foi forçado `NEXUS_META_SANDBOX_ACK=0` para manter o recebimento
  real **desabilitado**.
- Deploy de configurações `dep-dbcpou6i0phs73fko6u0` retornou `live`,
  mantendo o commit anterior `011a950c...`. Registros após o deploy
  mostraram linhas `HEAD / 404` e `GET / 404`, sem query string.
- Isso **não implanta** o código atualizado deste PR, não rotaciona token/DSN,
  não prova que todos os proxies estão livres de query logs, não assina
  eventos Meta e não envia ou recebe WhatsApp real.
- As credenciais historicamente expostas continuam exigindo rotação e o
  receptor novo requer revisão antes de qualquer troca de branch.
