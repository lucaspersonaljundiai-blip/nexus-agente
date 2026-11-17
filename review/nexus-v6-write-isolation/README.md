# Escrita Google isolada da V6

A política WRITE anterior venceu em 2026-11-15T21:03:18.936426Z e contém
CREATE, refresh, cancelamento e remarcação habilitados. Há uma credencial
WRITE antiga armazenada. Prorrogar essa política não é a ativação da V6.

Esta mudança preserva esses registros e oferece à V6 duas estruturas novas:

| Estrutura | Finalidade | Acesso de nexus_v6_runtime |
| --- | --- | --- |
| nexus_v6_google_write_oauth_v1 | intents, locks e credenciais cifradas | SELECT, INSERT, DELETE |
| nexus_v6_google_write_policy_v1 | política aprovada e revisão monotônica | SELECT |

O proprietário continua nexus_inbox_teste. A role V6 existente não pode
alterar políticas, criar objetos ou consultar namespaces legados. A conexão
confere banco, identidade real, memberships, ownership e privilégios efetivos
antes de devolver a conexão. O schema nexus_v6_test já usado pelo ledger V6
permanece permitido. O login do operador é consultado por conexão separada
READ ONLY da role de login existente.

O perfil v6-isolated-v1 separa namespaces SQL, HMAC e AAD AES-GCM. Copiar um
envelope legado para uma tabela V6 não o torna uma credencial/política V6.
O core recusa combinar repositórios de perfis diferentes. A verificação de
custódia de serviço legada não pode certificar esse novo perfil.

## Ativação preparada, ainda não executada

1. Revisar SCHEMA_REVIEW_ONLY.sql e confirmar o alvo privado. O SQL cria
   estruturas vazias e grants mínimos em transação; não é idempotente.
   Se algum schema já existir, parar e ler o estado, sem repetir DDL.
2. Aplicar uma única vez em sessão administrativa privada do PG18 TESTE e
   comprovar os privilégios pela conexão real de nexus_v6_runtime. O SQL não
   cria role/senha nem copia tokens, políticas ou journals antigos.
3. Guardar o DSN privado existente da role V6 no serviço de login como
   NEXUS_V6_GOOGLE_WRITE_POSTGRES_DSN. Não usar o DSN proprietário/Meta.
   Preservar NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN da role de login para as
   consultas de sessão. Usar enrollment_reference nova na configuração V6.
4. Registrar separadamente política V6 de enrollment com binding exato,
   consentimento explícito, referência de credencial calculada pelo vault
   V6 e prazo finito. CREATE/refresh/cancel/reschedule permanecem false.
   Nenhuma política ou aprovação é criada por este código/SQL.
5. Implantar e habilitar NEXUS_V6_GOOGLE_WRITE_ISOLATED_ENABLED=YES junto
   das flags já existentes de login/consentimento; executar consentimento
   Google de escrita uma única vez, verificando armazenamento e locks.
6. Autorização de CREATE e composição do executor privado são etapas
   posteriores. A inscrição Meta/linha V6 continua pendente; nenhum E2E
   é demonstrado por este PR.

Nenhum código de aplicação executa o SQL de revisão. O worker administrativo
permaneceu suspenso durante esta implementação local. Nenhuma chamada Google,
WhatsApp, concessão remota de acesso ou alteração de banco foi realizada.

## Validação local

PYTHONPATH=nexus_integrado:nexus_integrado/tests:tests python -m unittest
test_google_oauth_write_intents_pg test_google_oauth_write_vault_pg
test_v6_google_write_isolation test_v6_login_only_wsgi -q

49 testes passaram: transações simuladas, criptografia real AES-GCM,
duplicidade, commit incerto, replay cruzado, DSN/ACL e dispatch sem fallback.
Isso não constitui validação no PostgreSQL real nem E2E.
