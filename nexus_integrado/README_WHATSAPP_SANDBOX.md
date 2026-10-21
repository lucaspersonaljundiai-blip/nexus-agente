# NEXUS — adaptação de status WhatsApp (simulação isolada)

**Data:** 20/10/2026. **Versão:** 1.231 testes automatizados (231 históricos + 1.000 atuais). Nenhuma mensagem é enviada.

## O que esta implementação faz

`nexus_adaptacao/whatsapp_sandbox.py` integra a fila durável de propostas **somente a um adaptador simulado** de status. Requer `phone_number_id` e `app_secret` fornecidos pelo processo (segredo não salvo no SQLite). Simula o aceite de um handoff já autorizado e registra o ID **fictício** `mock.wamid.*` no mesmo commit SQLite do ACK local. Retornos de estado são testados com corpo bruto e assinatura `X-Hub-Signature-256` no formato HMAC-SHA256 usado pela API do WhatsApp, com verificação em tempo constante.

Cada status recebido deve se referir a um ID fictício já registrado, ter assinatura correta, pertencer ao canal da clínica configurada e passar por regras conservadoras de timestamp. O armazenamento mantém apenas identificadores técnicos, hash do claim, timestamps e estados; ignora duplicidades e evita regredir estados mais fortes (`sent` → `delivered` → `read`). `failed` é tratado como terminal no simulador; essa escolha não substitui a semântica operacional do provedor real.

O corpo de webhook contendo mensagem de **paciente** é rejeitado integralmente nesta etapa. Não se deve tratar respostas clínicas ou marcações do paciente como confirmações só porque um status de entrega chegou. Não há rota HTTP pública exposta e não se fazem chamadas externas.

## Reproduzir

```bash
cd nexus_integrado
python demo_whatsapp_sandbox.py
python -m unittest discover -s tests -p 'test_whatsapp_sandbox.py' -q
python run_tests.py
```

A demonstração usa exclusivamente clínica, pacientes e credenciais **fictícios**, banco SQLite temporário e relógio de teste. Todos os retornos da API marcam `messages_sent=0` e `demo_only=True`.

## Limites essenciais antes de usar WhatsApp real

1. Registrar e aprovar o negócio, conta WABA, número por clínica, templates e opt-in válido; configurar acesso seguro ao Graph API e webhooks HTTPS com TLS e assinatura de produção.
2. Criar *worker* real separado com autenticação, prevenção de duplicidade **do lado do provedor**, *fencing* distribuído, limites de envio, expiração/controle de templates e reconciliação do resultado HTTP inconclusivo. ACK de processamento local **não comprova entrega**.
3. Construir inbound de botões/menus e resolver paciente autenticado, associar respostas à proposta ainda válida, registrar consentimento/revogação, reconsultar calendário antes de aceitar e encaminhar exceções à recepção.
4. Proteger dados pessoais: LGPD, papéis, criptografia, retenção, monitoramento, auditoria externa, disponibilidade, backup e atendimento humano.
5. Executar piloto supervisionado, com autorização e acesso separado, sem tocar na agenda pessoal e sem enviar mensagens a pacientes reais durante a validação inicial.

**Decisão de segurança:** o arquivo atual jamais envia mensagens, inclusive quando recebe callbacks assinados. A função `signed_status_fixture()` existe apenas para criar dados simulados em testes e não deve ser exportada para interfaces acessíveis ao público.

**Não confundir:** 1.231 testes offline aprovados ≠ integração real aprovada. Projeto NÁUTILOS permanece independente.
