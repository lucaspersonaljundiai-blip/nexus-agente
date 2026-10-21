# NEXUS — Rodada de segurança e auditabilidade da pausa (21/10/2026)

**Situação:** desenvolvimento offline, **não é produção**. Base: PR #13, com **1.723 testes aprovados**. Esta entrega é um PR empilhado, sem atualização automática da main e sem NÁUTILOS.

## Cinco frentes preservadas e fortalecidas

**1. Segurança e LGPD.** Cada token fictício de `manage_pause` pode realizar apenas uma mudança, inclusive após reiniciar o processo. O SQLite armazena somente um resumo SHA-256 do token aleatório, estado da pausa, `clinic_id`, instante e revisão; não grava segredos, contatos, exames ou briefing. Token administrativo emitido antes de uma mudança posterior é recusado. Mudanças possuem histórico transacional de revisões por clínica, não uma trilha de identidade auditada.

**2. Atendimento e agenda.** `guarded_fictional_preflight` verifica a pausa antes **e depois** do cálculo fictício, exigindo a mesma revisão. Detecta pausas e retomadas ocorridas durante a avaliação, mesmo que o estado final seja novamente ativo. Nunca confirma consulta: para agenda real será necessária revalidação independente e confirmação do paciente.

**3. Integrações.** Foi implementada migração não destrutiva de bancos SQLite fictícios antigos (coluna `revision`). Não é banco de produção, lock distribuído, Google OAuth, Meta WhatsApp ou autenticação real de operador. Operações externas em andamento ainda demandarão interrupção coordenada, reconciliação, análise e autorização externa; a dupla leitura não torna o sistema atômico fora do SQLite.

**4. Cobrança.** O preflight continua exclusivamente de leitura, sem contagem de clique como paciente atendido, nenhuma fatura gerada nem variação de preço por mensagem/profissional. Regras anteriores de custos e margens permanecem na base.

**5. Captação.** Uma demonstração da clínica só pode ser mostrada para revisão humana se a clínica não estiver pausada e o funil B2B/consentimento e os cenários de custos forem coerentes. Nenhuma mensagem de prospecção enviada.

## Novas verificações

`tests/test_pause_revision_audit.py`: **21 cenários** de permissão usada uma vez, dupla alteração bloqueada, sobrevivência a reinício, auditoria, isolamento de clínicas, concorrência, grants antigos, banco legado migrado e pausa/retomada durante cálculo.

A regressão completa de GitHub Actions **deve ser conferida sobre o último commit**. A base anterior de 1.723 testes não é evidência suficiente para estas alterações.

## Restrições explícitas

- A emissão do `grant` de demonstração não confere identidade; **MFA/OIDC/autorização por clínica comprovados** permanecem pendentes.
- O `changed_at` depende do relógio fornecido pelo chamador; um backend real deverá ser dono do relógio e das chaves. Concessões emitidas exatamente no mesmo instante de uma alteração continuam dependendo de uso único, não de ordenação por tempo; não há garantia de revogação distribuída.
- A leitura final da pausa reduz janela de risco, mas não impede uma alteração após a resposta ter sido retornada.
- O banco fictício armazena IDs de clínicas e metadados operacionais. Se migrado para uso real, exige política LGPD, proteção de dados, criptografia, retenção e identificação auditada do operador.
- Nenhum deploy, mensagem, pagamento, paciente real, alteração de agenda ou integração externa ocorreu.
