# NEXUS — Sonda HTTP para webhook oficial Meta, desativada por padrão

Data: 21/10/2026. Branch isolada: `feature/nexus-meta-webhook-http-probe-20261021`.
Base de código: `release/nexus-offline-pilot-candidate-20261021`.

## Entrega

`nexus_adaptacao/meta_webhook_wsgi.py` oferece uma entrada WSGI **não implantada**,
separada do `hosted_demo.py` público, com rota fixa `/webhooks/whatsapp`.

- Sem `NEXUS_META_PROBE_ENABLED=1`, retorna **503**, inclusive ao GET de cadastro.
- GET verifica `hub.mode`, `hub.verify_token` e `hub.challenge` usando o
  contrato já testado de `meta_webhook_handshake.py`.
- POST exige `Content-Type: application/json`, tamanho de corpo conhecido e
  limitado, assinatura HMAC Meta sobre os bytes originais e uma única clínica
  permitida na configuração local, via `integration_envelope.py`.
- **POST validado também retorna 503**, deliberadamente: não há inbox durável
  de mensagens de pacientes, mapeamento de consentimento, processamento nem
  prova de entrega. Responder 200 aqui descartaria notificações silenciosamente.
- Não envia WhatsApp, não recebe evento real por padrão, não grava mensagens,
  não confirma consulta, não acessa Google, não habilita cobrança ou produção.
- Os retornos HTTP não contêm remetente, corpo de mensagem, assinatura nem segredos.

## Configuração apenas para teste local isolado

O protótipo é uma **interface de código**, não uma URL HTTPS publicada. Se houver
necessidade de executar um servidor de laboratório, configurar no processo
somente credenciais **fictícias** e usar ambiente isolado:

- `NEXUS_META_PROBE_ENABLED=1`
- `NEXUS_META_VERIFY_TOKEN`: segredo sintético de 32+ caracteres
- `NEXUS_META_APP_SECRET`: segredo sintético de 32+ caracteres
- `NEXUS_META_CLINIC_PHONE_IDS_JSON`: JSON de clínica fictícia para ID de canal fictício

Não colar token, chave do aplicativo, telefone real ou dados de paciente no
repositório, teste, chat, logs ou painel. Não configure a Meta para enviar
notificações reais a esta sonda: ela **não possui armazenamento durável** e
responde 503 inclusive a assinaturas válidas.

## Regressão focada

```bash
cd nexus_integrado
python -m unittest discover -s tests -p 'test_meta_webhook_wsgi.py' -q
```

Os cenários foram adicionados ao repositório. **Até a execução em CI ou teste
local reportado, não declarar que passaram.** A branch não abriu PR e não
disparou ações pagas nem deploy.

## Próximo portão

Antes de qualquer assinatura oficial ou webhook publicado, implementar
a entrada durável por clínica com criptografia, minimização de dados, consentimento,
identidade do remetente, deduplicação, retenção, monitoramento, reprocessamento
e handoff humano. Aí conectar cliques e confirmações à saga real de calendário
**somente após autorizações específicas e testes sandbox Meta**.

A aplicação `nexus-demo-sandbox` existente no Render permanece intacta.
