# NEXUS V6 — minuta de aviso de privacidade e checklist Meta (TRINITY)

> **RASCUNHO PARA REVISÃO. NÃO PUBLICAR, NÃO USAR COMO URL DA META, NÃO TRATAR COMO PARECER JURÍDICO.**
> Documento interno de coordenação (17/11/2026). Não altera a V6, não libera
> envio, criação de eventos, publicação do app nem produção. Aprovação humana e
> revisão jurídico-privacidade são necessárias antes de transformar a minuta
> em uma página pública verdadeira.

## Estado operacional MAIS RECENTE — 17/11/2026, ~10h BRT (substitui o diagnóstico de 08–09h)

**Não reabrir o bloqueio de publicação Meta.** O executor registrou o app WhatsApp V6 como **Publicado** e a URL pública `/privacidade` salva/persistida no painel em [#285/6948002897](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/285#issuecomment-6948002897). Trata-se de **evidência declarada pelo executor**, não de inspeção direta da Trinity no painel, comprovação jurídica do conteúdo nem autorização para replicar esse estado em produção clínica. A PR #296 é um roteiro genérico em DRAFT; a PR #297 continua sob titularidade NEO/Skynet. Nenhuma ação de republicar, fazer merge, deploy ou alterar o modo da Meta decorre desta minuta.

**Novo bloqueio P0 do teste (não jurídico):** o reteste solo, expressamente autorizado em [#79/6948038398](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/79#issuecomment-6948038398), teve `SLOT` aceito pela API, mas o painel Meta apontou **status `failed`, erro `131047`**, com recibo HMAC correlacionado a **1 saída** do novo run: janela de atendimento de 24 horas expirada. Segundo [#285/6948342146](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/285#issuecomment-6948342146), o STOP resultou em run CLOSED, zero cliques, reservas, mídias e Calendar CREATE, sem leases ativos e com políticas de escrita fechadas. Este status `failed` é **evidência da falha desta tentativa**; os ensaios anteriores sem status continuam `UNKNOWN`, e `ACCEPTED` não significa `DELIVERED`.

**Dependência concreta para a próxima tentativa:** o próprio destinatário autorizado precisa **iniciar voluntariamente nova conversa enviando “Oi” ao número de teste**, em canal privado, abrindo nova janela de 24h. Somente Skynet/NEO, depois de confirmar mensagem entrante e escopo da autorização, poderão preparar **nova** run/offer finita; **não reenviar o run encerrado, não utilizar template pago como atalho**, não assumir que o envio do “Oi” já ocorreu e não criar event/booking antecipado. Morpheus conserva V5. Trinity apenas confere evidências sanitizadas independentes. M0 **não comprovado**; G01–G10 **0/10 homologados E2E** (não são 10 falhas).

**Limite de escopo documental:** as orientações abaixo sobre obter URL/ativar Meta descrevem o **estado histórico de 08–09h ou implantação clínica FUTURA**, e **não são passos pendentes do piloto V6 atual**. A aprovação jurídica, regras de retenção e canal efetivo de direitos permanecem assuntos de revisão, mas **não são novo gate de START** imposto pela Trinity. Render não foi reconsultado nesta rodada por falta de workspace selecionado; último deploy de cleanup citado no GitHub continua relato do executor até readback independente.

## Atualização de coordenação — 17/11/2026, 09h BRT (histórico, superado pelo estado acima)

**Não criar segunda página pública.** A [PR #297](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/297) de NEO/Skynet passou a conter a **proposta específica do piloto V6**, com identificação e canal de privacidade fornecidos diretamente pelo responsável, texto HTML e rota `/privacidade` protegida por flag *default-off*. A identidade/contato estão **informados para o piloto**, mas não equivalem a CNPJ, aceitação jurídica, política vigente, autorização de publicação ou demonstração de funcionamento da URL.

**Divisão de artefatos:** a PR #297 é a candidata a página operacional, ainda **não publicada**; esta [PR #296](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/296) permanece apenas como **roteiro genérico de revisão jurídica, riscos e aceite** para o piloto e para futura operação com clínicas. Os campos entre colchetes abaixo pertencem ao **modelo genérico de uso clínico futuro**, não são campos faltantes da página piloto da #297. Não transportar esta minuta para o website nem abrir outra implementação paralela.

**Atenção ao empilhamento:** a PR #297 foi aberta sobre `neo/v6-welcome-media-20261117` (PR #295), e inclui alteração de rota WSGI e testes no próprio ramo; **não é uma publicação estática isolada pronta para merge**. Extrair exclusivamente a entrega aprovada, revisando a base e as dependências, fica com o responsável pela PR/implantação. Evitar promover runtime/mídia V6 apenas para mostrar uma política.

**Decisões ainda exigidas, sem supor aceite:** validar e adotar as regras propostas de base legal/participação voluntária, retenção e descarte manual, direitos dos titulares, relação com operadores e transferência internacional; obter revisão do responsável e Guardião/jurídico; autorizar separadamente a colocação da política em HTTPS público; verificar GET/HEAD sem login com a flag própria da página, ausência de placeholders/segredos; somente depois decidir sobre URL e publicação do app Meta em decisão distinta. A falta de `delivered`/cliques no piloto **não está causalmente atribuída** à condição de app não publicado. Caminho sandbox autorizado continua admissível e esta revisão documental **não acrescenta gate ao M0**.

## 1. Bloqueio concreto e escopo (histórico às 08h; não é o bloqueio Meta atual)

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
| Identificação do controlador | **INFORMADA PARA O PILOTO V6 na PR #297:** identidade do responsável; validar formalmente papel do controlador e relação com clínicas antes de qualquer uso clínico, sem presumir CNPJ ou pessoa jurídica |
| Relação clínica × fornecedor NEXUS | **PENDENTE:** definir quem decide finalidades (controlador) e quem opera sob instruções; pode variar entre clínica e fornecedor |
| Canal legítimo do titular | **INFORMADO PARA O PILOTO V6 na PR #297:** contato público confirmado pelo responsável; atendimento efetivo, procedimentos e papel de cada clínica ainda requerem validação |
| Escopo de dados | **PENDENTE:** confirmar campos reais coletados; WhatsApp/telefone, data/horário e motivo de consulta são **categorias possíveis**, não atestado de coleta efetiva |
| Dados de saúde | **PENDENTE:** se qualquer queixa, atendimento clínico ou informação de saúde for tratada, avaliar como dado sensível e minimizar o fluxo |
| Finalidade e base legal | **PENDENTE:** mapear atividade × finalidade × hipótese legal adequada, inclusive para dados sensíveis; não presumir consentimento como base universal |
| Fluxos/compartilhamentos | **PENDENTE:** mapear o uso efetivo de Meta/WhatsApp, Render, Google Calendar e cada destinatário; verificar contratos e transferências internacionais |
| Retenção e exclusão | **PENDENTE:** prazo real por categoria, backups, logs, requisitos legais e processo verificável de exclusão |
| Segurança e incidentes | **PENDENTE:** descrever apenas controles efetivamente implementados e canal de incidentes; não prometer criptografia ou anonimização universal |
| Atendimento aos direitos | **PENDENTE:** procedimento, contato, identidade do titular, responsáveis e prazos legais aplicáveis |
| URL e hospedagem | **PENDENTE:** página pública HTTPS do projeto/operador autorizado, sem login e com conteúdo acessível; **link de PR ou repositório privado não serve** |
| Estado/autorizações Meta | **PENDENTE:** titular rever requisitos atuais do painel e autorizar **separadamente** eventual modo público, termos, permissões e efeitos de produção |

## 3. Texto-base genérico para futura operação clínica (NÃO PUBLICAR)

**Este modelo não é a página piloto:** identidade e contato específicos do piloto estão na PR #297. Os colchetes abaixo são propositalmente genéricos para eventual uso com clínicas e não revogam os fatos informados para o piloto. Não substituir a proposta da PR #297 por este texto sem revisão substancial.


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

## 4. Procedimento de desbloqueio sem efeitos automáticos (apenas referência futura/histórica)

1. **Responsável pelo projeto + revisão jurídica/Guardião:** preencher e
   verificar todos os campos acima, especialmente identidade, dados
   sensíveis, retenção, canal de direitos e contratos. Aprovar versão final.
2. **Responsável pelo site/PR #297:** após separar e revisar o artefato público da base empilhada na PR #295, publicar a versão **aprovada** em endereço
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
