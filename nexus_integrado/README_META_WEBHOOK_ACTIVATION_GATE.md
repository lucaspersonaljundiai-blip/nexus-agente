# NEXUS — roteiro de ativação controlada do webhook WhatsApp Meta

**Status: NÃO conectado. NÃO publicável.** Esta é uma especificação de segurança
para o primeiro piloto, sem instalação de credenciais, sem custos pagos de IA,
sem chamadas Meta e sem pacientes reais. Não usar este arquivo como aprovação
de implantação. PR #26 é um rascunho isolado.

## Implementado neste ramo

- `nexus_adaptacao/meta_webhook_preflight_wsgi.py` oferece a classe
  `MetaWebhookPreflightWSGI`, **sem iniciar servidor**. O adaptador
  ensaia o caminho `/integrations/meta/webhook` com HMAC SHA-256
  `X-Hub-Signature-256`, limite de 64 KiB, host fixo, política de
  TLS atestado pelo código do servidor e validação estrutural da requisição.
- **POST válido sempre retorna 503**, sem ACK, persistência, agendamento ou
  envio. A verificação de GET é desabilitada por padrão e, quando habilitada
  apenas em teste, ecoa um desafio legítimo após verificação de token.
- `OfflineMetaActivePollBridge(strict_worker_only=True)` e
  `OfflineMetaReceiptReconciliation(strict_worker_only=True)`
  **bloqueiam os métodos legados** `register_fictional_outbound` e
  `record_trusted_mock_acceptance`. O único caminho de correlação no modo
  de simulação restrito é `OfflineMetaFencedReceiptWorker` sob lease
  não reutilizável e transação SQLite.
- A aplicação já hospedada `hosted_demo:application` continua **somente de
  leitura e sem rota de webhook**. O arquivo `render-demo-sandbox.yaml`
  permanece independente, com deploy automático desativado.
- Em todos esses módulos, não há cliente HTTP de envio, tokens Graph API,
  ligação com calendário real ou faturamento.

## Por que NÃO podemos responder HTTP 200 para eventos reais

O webhook de POST requer mais do que assinatura Meta correta:
recepção e registro durável auditável, roteamento exclusivo da clínica,
separação e criptografia das chaves, consumidor autenticado, idempotência,
tratamento de mensagens desconhecidas e operação de incidentes. Um ACK
sem essas condições permite perder silenciosamente conversas.

O serviço WSGI é propositalmente inviável de ativar em modo aberto:
`nexus.trusted_tls_edge` é uma asserção **interna** que uma eventual
integração HTTPS auditada deverá estabelecer; **não** deve derivar de
`X-Forwarded-Proto`, `Forwarded` ou de qualquer entrada do cliente.
WSGI não garante visibilidade dos cabeçalhos HTTP duplicados ou framing
transfer-encoding; o proxy/borda deverá validar o pedido bruto antes de
produzir o ambiente WSGI. Falta também proteção real de rate limit,
disponibilidade, anti-abuso, secret rotation e monitoramento.

O GET de subscrição, mesmo em modo teste, **não** instala aplicativo nem
prova posse do número; é apenas um handshake. **Não expor GET de verificação
em endereço público antes de o POST poder ser processado com segurança.**

## Checklist obrigatório antes de qualquer ambiente real

1. Inventário revisado da clínica, Meta Business/WABA, App ID e Phone
   Number ID, com permissões verificadas; número de teste separado do
   atendimento atual. Não trocar o WhatsApp principal da clínica.
2. HTTPS confiável, host/caminho fixos, revisão do proxy de borda,
   assinatura HMAC sobre bytes originais, limites de tamanho e taxa,
   bloqueio de cabeçalhos conflitantes e observabilidade sem PII.
3. Meta App Secret, verify token e token de acesso em gerenciador de
   segredos — nunca GitHub, logs, mensagens de chat ou variáveis públicas.
   A cada clínica, chave/rota e permissões independentes.
4. Caixa de entrada durável **com criptografia/KMS e retenção revisada**,
   fila, worker autenticado, transações de deduplicação e política LGPD
   validada. A simulação com SQLite local não supre esse requisito em
   hospedagem distribuída.
5. Worker de saída com credenciais restritas à Meta, autorização por
   clínica, consentimento verificável e janela de atendimento; respostas
   de status (aceite vs entregue vs lida) reconciliadas. Qualquer status
   incerto exige investigação antes de reenviar.
6. Confirmação em dois cliques, vínculo da enquete à mensagem ativa e
   revalidação da agenda antes de registrar consulta. Briefing do
   profissional preserva somente motivo, primeira consulta ou retorno e
   exames, nas abas apropriadas.
7. Homologação ponta a ponta **com dados fictícios e número autorizado
   de teste**, consentimento documentado, limites financeiros definidos
   e aprovação explícita antes de habilitar envio real.

## Testes locais sem rede

```bash
cd nexus_integrado
python -m unittest discover -s tests -p 'test_meta_webhook_preflight_wsgi_20261021.py' -v
python -m unittest discover -s tests -p 'test_meta_strict_worker_only_20261021.py' -v
python -m unittest discover -s tests -p 'test_hosted_demo.py' -v
```

**Custos:** esses testes usam somente Python e GitHub Actions existentes,
sem invocar Claude/OpenAI/Meta APIs pagas. Nenhum deploy ou alteração
de credenciais foi executado por esta tarefa.

**Critério de liberação:** demonstração pronta não é produção pronta.
A etapa seguinte depende de configurar (com autorização) a infraestrutura
real, o gerenciamento de segredos e os números de teste, e executar uma
revisão operacional e de segurança antes de assinar um webhook na Meta.
