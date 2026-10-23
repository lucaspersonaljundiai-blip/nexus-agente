# Deadline OAuth no host publicado

Em 23/10/2026, a composição foi preparada sobre o HEAD remoto
`c2d1646eef5079707abad11f86fe20a087cea07c` da branch de laboratório.
O deploy consultado foi `dep-dbdo8r67bikc73eaeip0`, live no código
`0866cc940b6fa4799b2cd61ae2a1dfcb60d003bd`, terminado às 16:00:17 UTC.
Os dois commits posteriores ao deploy alteram apenas documentação/evidência.

## Defeito e correção

O host novo compõe o backend OAuth sem a correção de deadline anteriormente
preparada em `7f26034072c8e8acc364d7270fc58034bc302196` e revisada no PR #63.
Uma sessão podia expirar durante a verificação da identidade, mas o backend
ainda chamava o armazenamento e devolvia 200. O host estava desativado; a
reprodução foi exclusivamente local, sem explorar qualquer endpoint publicado.

Esta composição reutiliza exatamente aquele backend corrigido e os dez testes
anteriores. O menor prazo entre intenção, sessão original e sessão resolvida é
revalidado após a troca do código e após a verificação da identidade, antes de
iniciar o armazenamento. Expiração retorna 403, libera a reserva e não permite
reutilizar o callback. Os perfis OIDC e somente leitura recebem a mesma proteção.

Quatro testes novos passam pelo GoogleIntegrationRuntime com cache de apps,
backend real e verificador RSA oficial, usando sessão, certificado, token
endpoint e vault sintéticos. Cobrem o instante exato da expiração, o instante
posterior, o callback válido de uso único e falha ao renovar certificados.
O builder é injetado: esses quatro casos não comprovam a configuração dos
adaptadores PostgreSQL criados pelo build_runtime real.

## Evidência reproduzida

- Código original: dez testes antigos produziram sete falhas; quatro testes
  novos do host produziram duas falhas. Nos nove casos, esperava-se rejeição e
  o backend retornou 200. Controles válidos continuaram passando.
- Com a correção: **285 testes PASS, zero falhas, erros ou pulados**, Python 3.12.
- 306 arquivos Python/SQL da base foram obtidos com hashes Git blob conferidos;
  somente o backend difere. Dois testes e este documento são adições.
- Backend final idêntico ao patch independente já revisado; nenhuma alteração
  de HMAC, consentimento, credencial, envio, branch alheia ou infraestrutura.

Com as dependências do projeto, incluindo google-auth, cryptography e psycopg:

```sh
cd nexus_integrado
PYTHONPATH=tests:. python -m unittest \
  test_google_oauth_backend_http test_google_oauth_callback_offline \
  test_google_oauth_identity test_google_oauth_identity_http \
  test_google_oauth_official_exchange test_google_oauth_operator_session \
  test_google_oauth_pg_storage test_google_oauth_readonly_preflight \
  test_google_operator_login test_google_operator_login_http \
  test_google_operator_login_pg test_family_pilot_receipts \
  test_morpheus_receipt_transactions test_published_oauth_receipts \
  test_morpheus_oauth_callback_deadline test_morpheus_published_oauth_deadline -q
```

## Estado observado e limites

Consulta independente do log privado Render às 16:00:15 UTC confirmou
NEXUS_PUBLISHED_PG passed=true, sender_bound=true, receipt_before_response=true,
duplicate_blocked=true, rollback_verified=true, temporary_tables_only=true e
external_sends=0. É PostgreSQL real com tabelas TEMP e HTTP fictício; não prova
entrega WhatsApp real nem durabilidade após reinício. OAuth continua desativado,
google_connected=false. Não houve execução de Google/Calendar ou Meta nesta revisão.

Próximo passo: revisar e incorporar esta composição antes de habilitar OAuth;
prosseguir com consentimento próprio do servidor e operações na agenda exclusiva
de testes quando os pré-requisitos estiverem disponíveis. A evidência de
WhatsApp real correlacionado continua pendente. Não houve merge, deploy, dispatch,
novo PR, mudanças persistentes de permissões ou custos nesta rodada.
