# NEXUS V8 — Gate de prontidão comercial e segurança
Data: 2026-12-04. Base de revisão: ed6cb26a32ae956cb01e34fbc43e10c7569b4627.
Escopo: revisão do relatório externo e requisitos de aceite. Não é certificação de conformidade nem autorização de implantação.

## Evidências e limites
- Existe nexus_integrado/requirements-hosted-demo.txt: nove dependências diretas fixadas. Render utiliza esse arquivo no build. Falta lock transitivo por plataforma/Python, hashes e inventário de artefatos; versões diretas fixadas não bastam.
- README raiz descreve o demonstrador de outubro; não representa todo o candidato V8.
- V8 usa PostgreSQL, não SQLite como banco operacional. Os journals, a reconciliação e a lista de espera existem; SQLite legado/demonstrador continua sujeito a isolamento. Atomicidade local não torna a API Google parte da transação PostgreSQL.
- CI 47388744637: 175 casos, 65 subtestes, recuperação de queda dupla, backup/restore de dez tabelas. Gate de histórico: 19 casos, 70 subtestes; 20 casos PostgreSQL congelados; 62 arquivos verificados. PostgreSQL descartável, Meta/Google simulados. Não prova produção.
- A proteção SQL incompleta da branch fix/v8-waitlist-postgres-guard-20261204 não está incorporada ao candidato. Não substituir a validação do manifesto por mera atualização de hash.
- Nenhuma evidência de homologação comercial, autorização real de renovação, armazenamento cifrado em todos os componentes, restore operacional, ou conformidade LGPD integral.
- Não localizados LICENSE, Dockerfile, docker-compose.yml e render.yaml na raiz do commit examinado. Ausência na raiz não prova ausência em todo o repositório.

## Critérios de bloqueio comercial
| ID | Área | Gravidade de prontidão | Entrega verificável |
|---|---|---|---|
| PRD-01 | Cadeia de dependências | P0 | Resolver runtime completo no Python/plataforma de implantação; registrar versões transitivas e hashes, SBOM, scanner de vulnerabilidades; build reprodutível e ausência de vulnerabilidade impeditiva sem exceção justificada. |
| PRD-02 | Análise de segurança | P0 | SAST/SCA em PR; inventário de findings por severidade/alcance; regressões de autorização e isolamento; DAST exclusivamente em staging autorizado, dados sintéticos; não executar teste destrutivo no endpoint operacional. |
| PRD-03 | Identidade | P0 | Inventariar superfícies reais e demo; bloquear demo no deploy operacional; autenticação administrativa individual, MFA ou controle equivalente validado por risco, revogação, rotação e RBAC por clínica; testes de tenant cruzado, tokens expirados e sessões. OAuth Google não substitui login administrativo. |
| PRD-04 | Dados sensíveis | P0 | Inventário de dados e fluxos incluindo mídia, logs, backups, WhatsApp/Meta e Google; verificar TLS e criptografia em repouso do provedor, limitar acesso e segregar chaves; avaliar criptografia de campos/arquivos conforme risco; testar restauração e rotação. Não inferir ausência de criptografia apenas do backend SQLite demonstrativo. |
| PRD-05 | LGPD | P0 | Definir controlador/operador, base legal por finalidade (inclusive art. 11), transparência, contratos e transferências; canal verificável de acesso/correção/portabilidade/eliminação quando aplicável, identidade e segregação do titular; política de retenção por categoria e base legal, exceções do art. 16, descarte e backup; validar com responsável jurídico/privacidade. |
| PRD-06 | Operação e auditoria | P0 | Runbook de build/deploy, rollback não destrutivo, resposta a incidentes, registro minimizado de acesso administrativo (ator, ação, escopo, resultado, data), custódia e retenção, alertas, evidência de acesso não autorizado negado; backups restaurados em isolamento. |
| PRD-07 | Integrações | P0 | Piloto autorizado com contas/agenda dedicadas, dados fictícios, cancelamento/remarcação, mídia, rate limit, timeouts, expiração/revogação e ACK incerto; reconciliação sem duplicação; evidência separada para Meta/Google reais. |
| PRD-08 | Implantação reproduzível | P1 | Fixar versão Python/OS e imagem ou build nativo; separar configuração de segredos; manifesto de runtime, smoke test, mínima autoridade; container opcional se o build nativo for reproduzível. Sem criar serviço pago sem aprovação. |
| PRD-09 | Licença e contratos | P1 antes de distribuição | Titularidade e licenças de terceiros; definir termos proprietários/comerciais ou licença escolhida pelo titular; não publicar licença aberta automaticamente. Acesso a SaaS por contrato não exige entregar código-fonte. |
| PRD-10 | Legado | P1 | Inventário do código histórico, chamadas realmente atingíveis, isolamento e testes; eliminar dependência não verificada da produção sem apagar evidência histórica. |
| PRD-11 | Segurança de sessão web | P0 se exposto | Inventário de rotas/cookies, CORS, CSP, cache, limitação de tentativa, expiração, autenticação por cabeçalho e CSRF em autenticação ambiente/cookies quando aplicável; testes de browser e isolamento de sessão. |
| PRD-12 | Concorrência e recuperação V8 | P0 | Concluir guarda SQL, validar invariantes e manifesto, auditoria independente, backup/restore operacional, preflight autorizado e plano de avanço/rollback. Não reimplantar worker anterior que ignora journals pendentes. |

## Regras legais
Lei 13.709/2018, arts. 5 II, 11, 15-16, 18, 37, 46-49: https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709compilado.htm
Guia ANPD de segurança da informação: https://www.gov.br/anpd/pt-br/assuntos/noticias/anpd-publica-guia-de-seguranca-para-agentes-de-tratamento-de-pequeno-porte
A lei exige medidas proporcionais ao risco, não determina que todo sistema use especificamente OIDC, MFA ou SQLCipher. Direitos de eliminação têm hipóteses e exceções; não apagar registros sujeitos a dever de conservação. Prazos e base legal dependem do papel e finalidade e precisam ser aprovados. Este documento não cria política aprovada nem declara conformidade.

## Ordem
1. Bloqueios P0 já existentes + cadeia de dependências e triagem SAST/SCA.
2. Delimitação da superfície operacional e prova de autenticação/autorização/segurança de armazenamento.
3. Governança LGPD e operação; implantação reproduzível.
4. Piloto externo autorizado e aceite; só depois liberação comercial.

Não criar V9. Não enfraquecer controles, não expor banco à internet, não usar dados reais para CI e não alterar produção a partir desta revisão.
