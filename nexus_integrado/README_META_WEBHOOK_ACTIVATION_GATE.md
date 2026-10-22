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


## Fronteira ASGI de cabeçalhos brutos (componente adicional, não implantado)

O módulo `nexus_adaptacao/meta_webhook_preflight_asgi.py`
disponibiliza `MetaWebhookPreflightASGI` para uma **simulação em memória**
de requisições ASGI. Não inicia servidor, não abre portas e não é montado
no `hosted_demo.py` ou em qualquer aplicação Render. Nenhum endpoint
público foi alterado.

O contrato anterior em WSGI não consegue distinguir corretamente
todos os cabeçalhos HTTP duplicados depois da normalização pelo servidor.
O contrato ASGI recebe a lista **bruta e ordenada** de pares
`(name, value)` e rejeita qualquer repetição, mesmo que os valores sejam
iguais, além de nomes não canônicos, caracteres de controle, nomes proibidos
e cabeçalhos em excesso. **Ainda é obrigação do servidor/proxy garantir
que essa lista representa fielmente os bytes recebidos.**

Para POST exige assinatura `X-Hub-Signature-256` única, `Content-Length`
inteiro positivo, `Content-Type` exato, host fixo, caminho canônico,
sinalização interna de HTTPS e limites de tamanho. Lê o corpo por eventos
`http.request`, recusando desconexão, truncamento, tamanho declarado
diferente do real, fluxos com mais de 128 quadros e ultrapassagem dos
64 KiB. Depois aplica a verificação HMAC e roteamento de clínica do
contrato existente. **Mesmo um POST autenticado retorna 503 e não gera
ACK Meta, registro de paciente ou envio.**

GET de confirmação de assinatura é desabilitado por padrão; só é aceito
mediante `enable_test_get=True` local, rota/host exatos, sem corpo
HTTP e com token de verificação correto. Um 200 em GET nessa simulação
não instala nem autentica um aplicativo da Meta.

### Limitações adicionais para integração real

- O indicador `scope["nexus.trusted_tls_edge"]` é de uso exclusivo
  da infraestrutura de borda **confiável e auditada**. Nunca copiá-lo de
  `X-Forwarded-Proto`, `Forwarded` ou outro cabeçalho do cliente.
- `scope["scheme"] == "https"` **não** comprova por si só TLS real.
  O proxy deve impor limites de cabeçalhos, rate limits, bloqueio de
  request smuggling, timeouts e requisições com framing duplicado.
- O controle de 128 quadros é um limite de memória/CPU; ele não é
  um timeout de leitura. Timeout contra clientes lentos precisa vir
  do servidor ASGI/proxy, a ser revisado.
- Não há KMS, fila durável, worker de produção, controle real de
  consentimento ou conciliação de mensagens. Por isso a resposta do
  fornecedor continua bloqueada com HTTP 503.

### Testes unitários sem rede

```bash
cd nexus_integrado
python -m unittest discover -s tests -p 'test_meta_webhook_preflight_asgi_20261021.py' -v
```

Os 34 novos testes cobrem assinatura e corpo corretos, cabeçalhos
duplicados ou perigosos, Host e rota ambíguos, corpo particionado,
desconexão, truncamento, excesso de quadros, JSON com chave duplicada,
evento de outra clínica, GET desabilitado, verificação GET em modo
local de teste, proteção contra vazamento de segredos e respostas sempre
não confirmadas para eventos de POST.

**Não autoriza implantação, publicação do webhook, cobrança, chamadas
pagas de IA, assinatura real de aplicativo Meta ou contato com pacientes.**
