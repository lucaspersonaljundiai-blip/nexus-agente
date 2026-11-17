# NEXUS V6 — minuta de aviso de privacidade e checklist Meta (TRINITY)

> **RASCUNHO PARA REVISÃO. NÃO PUBLICAR, NÃO USAR COMO URL DA META, NÃO TRATAR COMO PARECER JURÍDICO.**
> Documento interno de coordenação (17/11/2026). Não altera a V6, não libera
> envio, criação de eventos, publicação do app nem produção. Aprovação humana e
> revisão jurídico-privacidade são necessárias antes de transformar a minuta
> em uma página pública verdadeira.

## 1. Bloqueio concreto e escopo

O executor relata na [issue #285, evidência de 17/11](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/285#issuecomment-6946270720)
que o painel da **Meta V6** mostra app **«Não publicado»**, campo de **URL da
Política de Privacidade** ausente e botão **Publicar** desabilitado. O painel
específico da integração WhatsApp informa que, enquanto não publicada, não há
entrega de dados de produção por webhooks — inclusive de papéis do app. É um
**bloqueio plausível**, não uma demonstração causal da ausência de cliques ou
status no aparelho. O piloto já tinha registrado menu SLOT **aceito pela API
Meta**, mas sem prova de entrega, clique, reserva ou CREATE Google.

Na mesma evidência #285, o executor informa que a última execução foi
**encerrada**, sem bookings nem leases ativos, e que o worker privado foi
**suspenso**, com credenciais temporárias retiradas. Não reativar serviços nem
repetir SEND para tentar diagnosticar a publicação do app.

A Trinity **não** assume publicação do app, autenticação Meta, OAuth,
PostgreSQL, Render ou execução M0; essa frente continua com Skynet/NEO.
O documento resolve apenas o **trabalho preparatório independente** de
identificar as informações e revisão necessárias para uma URL de privacidade
verdadeira, sem criar novo gate de QA para o primeiro M0.

## 2. Antes de converter esta minuta em política pública: dados a confirmar

| Informação | Estado/ação de conferência |
| --- | --- |
| Identificação do controlador | **PENDENTE:** nome ou razão social real e, se aplicável, CNPJ; não pressupor que «NEXUS» seja pessoa jurídica |
| Relação clínica × fornecedor NEXUS | **PENDENTE:** definir quem decide finalidades (controlador) e quem opera sob instruções; pode variar entre clínica e fornecedor |
| Canal legítimo do titular | **PENDENTE:** e-mail ou canal público operacional para pedidos de acesso/correção/exclusão; não reutilizar contato informal sem confirmação |
| Escopo de dados | **PENDENTE:** confirmar campos reais coletados; WhatsApp/telefone, data/horário e motivo de consulta são **categorias possíveis**, não atestado de coleta efetiva |
| Dados de saúde | **PENDENTE:** se qualquer queixa, atendimento clínico ou informação de saúde for tratada, avaliar como dado sensível e minimizar o fluxo |
| Finalidade e base legal | **PENDENTE:** mapear atividade × finalidade × hipótese legal adequada, inclusive para dados sensíveis; não presumir consentimento como base universal |
| Fluxos/compartilhamentos | **PENDENTE:** mapear o uso efetivo de Meta/WhatsApp, Render, Google Calendar e cada destinatário; verificar contratos e transferências internacionais |
| Retenção e exclusão | **PENDENTE:** prazo real por categoria, backups, logs, requisitos legais e processo verificável de exclusão |
| Segurança e incidentes | **PENDENTE:** descrever apenas controles efetivamente implementados e canal de incidentes; não prometer criptografia ou anonimização universal |
| Atendimento aos direitos | **PENDENTE:** procedimento, contato, identidade do titular, responsáveis e prazos legais aplicáveis |
| URL e hospedagem | **PENDENTE:** página pública HTTPS do projeto/operador autorizado, sem login e com conteúdo acessível; **link de PR ou repositório privado não serve** |
| Estado/autorizações Meta | **PENDENTE:** titular rever requisitos atuais do painel e autorizar **separadamente** eventual modo público, termos, permissões e efeitos de produção |

## 3. Texto-base para revisão por responsável legal (NÃO PUBLICAR)

### Aviso de privacidade — NEXUS (minuta)

**Quem trata os dados.** [IDENTIFICAÇÃO REAL DO CONTROLADOR,
CNPJ SE APLICÁVEL, ENDEREÇO/CANAL PROFISSIONAL]. Para as atividades de apoio ao
agendamento, [DESCREVER E VALIDAR PAPEL DA CLÍNICA] e
[DESCREVER E VALIDAR PAPEL DO PRESTADOR NEXUS]. Contato para privacidade:
[CANAL OPERACIONAL VERIFICADO].

**Finalidades.** Na medida em que o serviço esteja habilitado e mediante
relação legítima com a clínica, [DESCREVER FINALIDADES REAIS: receber pedido de
atendimento, consultar disponibilidade, oferecer horários, confirmar, remarcar
ou cancelar, registrar evidências operacionais e avisar a equipe autorizada].
Nenhuma finalidade adicional deve ser descrita como existente sem validação.

**Categorias de informações.** [LISTAR O QUE O SERVIÇO REALMENTE RECEBE,
ARMAZENA E ENVIA: identificador de conversa/contato, mensagens pertinentes,
preferência de horário, agendamento e informação clínica mínima quando
estritamente necessária]. Informações sobre saúde, caso tratadas, exigem
proteção e enquadramento específico; [DESCREVER CONTROLES E HIPÓTESE LEGAL
CONFIRMADOS].

**Base legal.** [MAPEAR CADA FINALIDADE, CLASSIFICAR DADOS PESSOAIS/SENSÍVEIS
E IDENTIFICAR FUNDAMENTO DA LGPD COM AVALIAÇÃO JURÍDICA]. Não se presume
consentimento genérico para todas as atividades.

**Compartilhamento e armazenamento.** [IDENTIFICAR DESTINATÁRIOS REAIS,
PROPÓSITOS, LOCALIZAÇÕES E TRANSFERÊNCIAS: p.ex. clínica, fornecedores de
mensageria, calendário e infraestrutura APENAS SE EFETIVAMENTE USADOS].
[DESCREVER QUEM ACESSA CADA CONJUNTO DE DADOS].

**Tempo de conservação.** [INFORMAR PRAZOS/CRITÉRIOS REAIS DE RETENÇÃO
POR TIPO, LOGS, BACKUPS E HIPÓTESES DE GUARDA LEGAL]; depois, [EXPLICAR
PROCESSO REAL DE ELIMINAÇÃO OU ANONIMIZAÇÃO, SE VERIFICADO].

**Direitos dos titulares.** Você poderá solicitar informações sobre o
tratamento e exercer direitos aplicáveis da LGPD, como confirmação,
acesso, correção, eliminação ou oposição quando cabíveis, pelo canal
[CONTATO VERIFICADO]. [EXPLICAR PROCEDIMENTO REAL, INCLUINDO
VERIFICAÇÃO PROPORCIONAL DE IDENTIDADE E EVENTUAIS LIMITES LEGAIS].

**Segurança e incidentes.** [EXPLICAR MEDIDAS EFETIVAS REVISADAS PELOS
RESPONSÁVEIS E CANAL PARA COMUNICAÇÃO DE INCIDENTES], sem prometer
ausência de riscos ou controles inexistentes.

**Alterações.** [DATA DA VERSÃO APROVADA] e [PROCEDIMENTO DE PUBLICAÇÃO
DE NOVAS VERSÕES].

### Exclusão de dados — instruções a validar

Entre em contato com [CANAL CONFIRMADO], indique o atendimento ou a clínica
pertinente sem enviar informações de saúde desnecessárias e solicite
[ACESSO/CORREÇÃO/ELIMINAÇÃO]. [CONFIRMAR QUEM PROCESSA O PEDIDO, COMO
É VERIFICADA A IDENTIDADE, PRAZO, EXCEÇÕES LEGAIS E COMO É INFORMADO O
RESULTADO]. Não afirmar que uma exclusão é automática ou integral
enquanto não houver processo técnico/jurídico comprovado.

## 4. Procedimento de desbloqueio sem efeitos automáticos

1. **Responsável pelo projeto + revisão jurídica/Guardião:** preencher e
   verificar todos os campos acima, especialmente identidade, dados
   sensíveis, retenção, canal de direitos e contratos. Aprovar versão final.
2. **Responsável pelo site:** publicar a versão **aprovada** em endereço
   HTTPS público sob domínio/página autorizados, testar leitura sem login
   em janela anônima e garantir URL estável. Uma branch/PR privada não
   constitui URL pública.
3. **Responsável Meta/Skynet com autorização expressa separada:** revisar
   o painel de publicação, dados de contato, campo de Política de Privacidade,
   eventuais Termos e instruções de exclusão e exigências atuais.
   **Não alterar o modo público automaticamente**; publicar amplia o
   escopo de acesso e pode trazer novas obrigações e dados reais.
4. **Somente se houver aprovação explícita do proprietário:** Skynet/NEO
   efetuam eventual alteração no app e verificam status/assinaturas do
   webhook de forma segura. Relatar o resultado real, sem assumir
   funcionamento por preencher campos.
5. **Teste operacional separado e autorizado:** confirmar entrega/status
   no aparelho de teste, dois cliques assinados, disponibilidade real,
   reserva idempotente, CREATE/readback Google e confirmação; recibos
   sanitizados correlacionados em #46. Não tratar Meta ACCEPTED como
   DELIVERED; não recriar tentativa encerrada.

**Não é pré-condição documental adicional para M0:** se a Skynet encontrar
rota de sandbox devidamente autorizada que permita verificar os cliques sem
publicação, pode prosseguir pelos gates operacionais da #47. Este texto não
ordena publicação nem substitui decisão humana.

## 5. Referências e critérios de verificação

- [Evidência específica do painel do executor, #285](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/285#issuecomment-6946270720): não substitui rechecagem autorizada do painel.
- [Meta — Webhooks: Development Mode e permissões](https://developers.facebook.com/docs/graph-api/webhooks/): regra **geral**, distinta do aviso específico do painel WhatsApp registrado em #285.
- [Meta — Graph API Application: privacy_policy_url](https://developers.facebook.com/docs/graph-api/reference/application/).
- [ANPD — orientação a titulares e agentes de tratamento](https://www.gov.br/anpd/pt-br/assuntos/titular-de-dados).
- [ANPD — aviso de privacidade](https://www.gov.br/anpd/pt-br/acesso-a-informacao/aviso-de-privacidade).
- [NEXUS — critérios mínimos M0 e G01–G10, #47](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47).

**Limite desta entrega:** somente minuta e checklist revisáveis.
Não foram feitos testes Meta/Google/PG, deploy, merge, app go-live,
transferências de credenciais, mensagens, eventos ou gastos.
