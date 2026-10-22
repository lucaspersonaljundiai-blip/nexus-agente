# NEXUS — fila durável técnica para WhatsApp (somente offline)

**21/10/2026.** Implementação isolada na branch
`feature/nexus-whatsapp-durable-inbox-20261021`, construída sobre a sonda
HTTP de webhook Meta. **Não foi implantada no Render nem conectada ao WhatsApp
real.** Sem mensagens enviadas, sem alteração de agendas e sem créditos de IA.

## O que o novo módulo permite

Arquivo: `nexus_adaptacao/durable_meta_inbox.py`

- Recebe somente eventos **sintéticos** de status e respostas interativas,
  em chamada local a `DurableMetaInbox.ingest()`.
- Verifica HMAC-SHA256 sobre os bytes originais pelo módulo existente
  `integration_envelope.py`, e recusa chaves JSON duplicadas e roteamento
  ambíguo entre clínicas.
- Persiste o lote inteiro numa transação SQLite (WAL e synchronous=FULL),
  ou não grava nada; reenvios idênticos retornam contagem de duplicatas.
- Grava **somente HMACs com chave separada** para IDs da Meta, remetente,
  contexto e opção selecionada, mais estados e timestamps técnicos. **Não
  grava números dos pacientes, texto de conversa ou conteúdo dos exames**.
- Mantém uma fila separada por clínica, com concessão de tarefa
  (`claim`), prazo de processamento, token de lease, confirmação protegida
  (`finish`), retentativas limitadas e quarentena de incidentes.
- Arquivo SQLite local criado em modo privado `0600`, recusando banco local
  preexistente legível por outros usuários.
- Retornos sinalizam explicitamente `http_ack_authorized=False`,
  `messages_sent=0` e `bookings_confirmed=0`.

O processamento `finish(successful=True)` significa **somente** que um
trabalhador técnico encerrou uma tarefa; não prova entrega, consentimento
ou agendamento.

## Testes executados localmente

```bash
cd nexus_integrado
python -m unittest discover -s tests -p 'test_durable_meta_inbox.py' -v
```

**20 testes focados aprovados no ambiente local**: assinatura forjada, clínica
incorreta, JSON ambíguo, texto clínico rejeitado, transação atômica, dedupe após
reinício, proteção de dados no arquivo, leases vencidos, isolamento entre
clínicas, concorrência e quarentena.

Os arquivos de produção e teste enviados ao GitHub foram comparados com o
código local pelo SHA de conteúdo Git, garantindo identidade com o conteúdo
testado. Isso **não** substitui suíte integral ou CI remoto.

## Por que o endpoint HTTP continua respondendo 503?

O `meta_webhook_wsgi.py` **não foi modificado** nesta etapa. Ele continua
recusando ACKs POST e não chama esta fila. Essa decisão é intencional:

1. Ainda falta identificar o paciente real e seu consentimento por clínica.
2. Falta transporte autorizado de resposta à seleção/confirmação com enquetes,
   rechecagem do calendário real, tratamento de incidentes e atendimento humano.
3. A fila de protótipo descarta texto livre por segurança, logo **não pode
   receber todo o tráfego real** nem garantir que eventos da Meta possam ser
   confirmados como ingeridos.
4. SQLite em disco efêmero do Render gratuito **não garante durabilidade entre
   reimplantações** ou múltiplas instâncias. Necessita de backend durável de
   produção, backup, monitoramento e recuperação.
5. Metadados pseudonimizados ainda são dados pessoais potencialmente
   identificáveis por correlação. Política LGPD de retenção, exclusão, acesso,
   criptografia em repouso e auditoria não está concluída.
6. O digest da escolha não resolve sozinho uma opção para o motor clínico;
   a associação autenticada entre paciente, oferta e clique deve ser
   implementada e validada, sem confiar na assinatura do provedor como
   identificação do paciente.

**Não configure callback da Meta para esta implementação e não use pacientes
reais.** Qualquer alteração de serviço, registro WABA ou uso de crédito pago
deve ser comunicada e autorizada previamente.

## Próxima etapa sugerida

Criar o adaptador de processamento, **ainda em sandbox sintético**, com
associação autenticada paciente/oferta/clique, verificação de consentimento,
segundo clique explícito e integração ao mecanismo protegido de revalidação
das agendas. Em paralelo desenhar armazenamento gerenciado durável para
eventos reais sem depender do disco efêmero de demonstração.
