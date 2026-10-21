# NEXUS — Candidato consolidado de pré-piloto OFFLINE

Data: 21/10/2026. Proposta de consolidação de código a partir da branch `feature/nexus-vacancy-exact-scope-20261021`.

## Estado auditável

- Base acumulada: branch de desenvolvimento com **1.978 testes automatizados aprovados em 65 módulos**. Referência: GitHub Actions #39592321038, commit `092028ae68fa1bc9919ca737123ca4d389392a31`.
- O candidato reúne o trabalho até o PR #24: agendamento, confirmação em duas etapas, cancelamento, antecipação, cascata de recuperação de vagas, recibos fictícios assinados, custo interno por clínica, UI fictícia e verificação B2B.
- Comparação GitHub com `main` em 21/10/2026: histórico linear **97 commits à frente, sem commits divergentes**; todos os arquivos alterados pertencem ao projeto NEXUS, workflow de testes, documentação ou blueprint isolado do próprio NEXUS. Nenhuma alteração ao projeto NÁUTILOS.
- **Isto não significa que os 97 commits já foram revisados por um engenheiro humano**. CI é sinal necessário, mas insuficiente para validar segurança, conformidade e produto.

## Cinco frentes

### 1. Segurança e operação

Os modos offline possuem separação lógica de clínicas, transações locais SQLite, registros e quarentena de mensagens com resultado incerto, validação estrita de status fictício, bloqueio de replay de reserva, mecanismos de pausa/revisão, verificações de sessões atestadas externamente e confirmação explícita. Não se trata de segurança de produção: autenticação real, controles de acesso auditados, logs, backups, observabilidade e testes de restauração ficam pendentes.

### 2. Agenda e recuperação de vagas

A agenda fictícia cobre escolhas por dia/horário e opção sem preferência, bloqueio de conflito e dois cliques antes de confirmar. Cancelamento só libera vaga quando o motor durável recebe confirmação do calendário simulado. A oferta de vaga recuperada é limitada à vaga confirmada, não a outras opções da fotografia original. O mecanismo existente de cascata avalia opções elegíveis e seus estados; **não há agente conectado a clínicas reais**.

### 3. Google Calendar, WhatsApp e hospedagem

Existe demo pública isolada no Render em plano gratuito, pinada a uma branch `work/hosted-demo-20261021`, com implantação marcada `live` pelo painel do provedor. Esse serviço **não inclui automaticamente o código novo** da branch candidata; alterações posteriores aos seus commits devem passar por revisão e implantação manual de **versão fictícia**.

O conector Google Agenda do ChatGPT consegue ler um calendário secundário `NEXUS — TESTES`, mas **não fornece autorização OAuth própria ao backend do NEXUS**. Webhooks e recibos de custo do repositório usam fixtures, não a API oficial Meta. Não divulgar que há integração real ativa.

### 4. Monetização e controle financeiro

Contrato pretendido: **uma assinatura mensal por clínica**, com limite de **pacientes distintos efetivamente atendidos pelo assistente por mês** e excedente por paciente adicional. A reserva de custos internos de mensagens/IA permanece **interna**, sem cobrança ao cliente por mensagem, token, letra ou profissional. Tarifas reais, plano comercial final, impostos, obrigações fiscais e reconciliação de despesas precisam de aprovação.

### 5. Captação

Há pesquisa inicial de potenciais clínicas na região de Jundiaí, mas **nenhuma clínica foi conquistada ou abordada automaticamente**. A qualificação depende de autorização de contato empresarial, diagnóstico de demanda/volume, custo operacional, demonstração fictícia e decisão humana para proposta.

## Regras centrais do briefing

O briefing destinado ao profissional deve conter **somente** motivo da consulta, indicação de **primeira consulta ou retorno**, e **se existem exames e quais**. Dados cadastrais, convênio, histórico e observações devem estar em abas separadas, acessíveis apenas ao profissional autorizado. Se algo estiver faltando, a recepção deve perguntar o essencial sem deixar um relatório incompleto parecer pronto.

## Barreiras ANTES do primeiro piloto real

O software já inclui um avaliador de **nove requisitos externos de produção**, todos dependentes de evidência não obtida apenas com testes offline:

1. Canal oficial Meta/WhatsApp, webhooks válidos, identidade e limites de envio.
2. OAuth Google próprio, escopos mínimos, isolamento por clínica e revogação.
3. Escrita de agenda com reconciliação transacional/idempotente e proteção entre calendários.
4. Isolamento e autenticação de clínicas e operadores auditados.
5. Banco de dados de produção, transações e migrações.
6. Teste documentado de backup e restauração.
7. LGPD, base legal, contrato, retenção, atendimento de titulares.
8. Monitoramento, alertas, revisão humana e desligamento emergencial efetivo dos workers.
9. Piloto completo com dados fictícios/contas de teste, validação clínica e autorização formal.

`assess_production_readiness({})` retorna autorização de produção **falsa**. Mesmo se os nove gates futuramente forem satisfeitos, há autorização humana separada. Nenhum acesso real a pacientes, envio ou integração deve ser ativado por merge de código.

## Estratégia de consolidação

Este candidato é apresentado como um **único PR em rascunho contra `main`** para facilitar avaliação do conjunto, sem mesclar 18 ramos intermediários individualmente nesta etapa. Revisão de segurança, segredos, endpoints, dependências e testes deve preceder a fusão; branch de serviço Render permanecerá isolada. O PR único é uma proposta de código, **não um lançamento público**.

Nenhuma ação de pagamento, mensagem, calendário real, banco do cliente ou NÁUTILOS ocorreu durante a consolidação.
