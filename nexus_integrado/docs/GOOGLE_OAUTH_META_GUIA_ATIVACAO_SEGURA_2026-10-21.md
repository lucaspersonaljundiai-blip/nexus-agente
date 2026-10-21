# NEXUS — implantação responsável de Google OAuth e webhook Meta

Data: 21/10/2026. Ambiente atual: somente simulação; nenhum paciente, calendário ou número WhatsApp foi alterado nesta etapa.

## Evidência reproduzível
- A agenda secundária `NEXUS — TESTES` foi localizada no conector Google Calendar do ChatGPT. Uma consulta de ocupação de 22/10 a 29/10/2026 não retornou bloqueios, porém isso **não representa vagas reais**; falta configuração de escala de profissionais, serviços e duração.
- O módulo `nexus_adaptacao/google_oauth_readonly_preflight.py` e seus testes modelam intenção de consentimento OAuth por clínica, vinculando estado anti-CSRF, PKCE S256, URI de retorno HTTPS exata, calendário permitido e validade de 10 minutos. Só armazena hashes dos valores temporários; nunca chama o Google nem recebe acesso real.
- O módulo pré-existente `google_clinic_reader.py` usa a API de eventos somente leitura por escopo de calendário/profissional/unidade e bloqueia falhas de autorização. **Escopos OAuth do Google são concedidos ao usuário/conta e não isolam magicamente um calendário**. O backend precisa aplicar a lista de agendas a cada GET, inclusive após autenticação.
- O módulo `meta_webhook_handshake.py` valida localmente desafio GET da Meta; `integration_envelope.py` verifica HMAC sobre bytes crus antes de interpretar JSON. Não há endpoint público Meta configurado, aplicativo WhatsApp Business conectado ou envio real.

## Próxima etapa Google (sem acesso à agenda pessoal)
1. Criar projeto de teste e aplicativo OAuth no Google Cloud, sob conta controlada pelo proprietário. Conferir termos/custos ANTES de ativar qualquer serviço pago.
2. Registrar domínio/URI HTTPS final do **backend de testes**, não o endereço da demonstração fictícia do Render. Manter ambientes de demonstração e integração separados.
3. Configurar conta/consentimento de teste e cliente OAuth tipo servidor web com escopo mínimo `https://www.googleapis.com/auth/calendar.events.readonly`. Criar o vínculo explícito entre clínica, profissional, unidade e o calendário separado.
4. Usar **biblioteca OAuth oficial** para autorização, troca e renovação de tokens. Validar `state`, PKCE, redirect e escopos realmente concedidos; não confiar em um `code_received=true` isolado.
5. Armazenar client secret e refresh token em cofre privado, nunca GitHub, comentários, screenshots nem chat. Exigir autorização verificável do titular, revogação, logs mínimos e auditoria.
6. Testar somente leituras de eventos do calendário de testes. Resultado sem eventos não cria horário; agenda NEXUS só oferta vagas previamente configuradas. Escrita de evento fica BLOQUEADA até autorização separada e validação de concorrência, dupla confirmação e reconciliação.
7. Exigir ambiente com persistência confiável, identidade com MFA/OIDC, backups restaurados, monitoramento e LGPD antes de qualquer paciente real.

## Próxima etapa Meta/WhatsApp
1. Provisionar app Meta Developers de testes, conta WhatsApp Business e número de teste do provedor, após aprovar termos e qualquer custo.
2. Configurar HTTPS público isolado para handshake GET e POST, com segredos em cofre (Meta app secret e verify token). O front da demonstração Render jamais deve virar endpoint receptor de pacientes.
3. Validar challenge GET e o header `X-Hub-Signature-256` com HMAC sobre corpo bruto. Conferir ID do canal atribuído à clínica; recusar lote contendo múltiplas clínicas e cargas duplicadas/ambíguas.
4. Somente em ambiente de testes fictícios, comprovar replay, deduplicação, status incerto, opt-out, consentimento, custo Meta, segunda confirmação, janela de resposta, fuso e falha de provedor.
5. Não enviar mensagens reais, contatar clínicas, faturar ou gravar agendamentos sem autorização específica.

## Regras fixas do produto
- Briefing profissional: apenas **motivo da consulta; primeira consulta ou retorno; se possui exames e quais**. Cadastro, histórico, contatos e observações só em áreas separadas.
- Enquete: perguntar prioridade por dia ou por horário; depois apresentar somente opções verificadas. Seleção inicial não equivale a confirmação. Revalidar antes de gravar.
- Comercial: uma assinatura por clínica, faixas por pacientes únicos atendidos pelo assistente, excedente por paciente. Custos por tokens/mensagens são internos, não cobrados individualmente.
- Qualquer consumo de créditos pagos do Claude durante desenvolvimento requer aviso, estimativa e autorização explícita ANTES. Nenhuma chamada Anthropic foi efetuada nesta etapa.

## Limites técnicos
`google_oauth_readonly_preflight.py` é **contrato offline**, não um servidor OAuth: a aprovação booleana depende de autenticação externa; a transação SQLite é um teste local, não armazenamento multiempresa pronto. O Google OAuth de produção deve usar bibliotecas suportadas, sessão do usuário autenticado, PKCE guardado no servidor, verificação da conta, autenticação HTTPS, criptografia e revogação. Não ativar integração com o código atual sem esses controles.

Referência Google: https://developers.google.com/identity/protocols/oauth2/web-server
