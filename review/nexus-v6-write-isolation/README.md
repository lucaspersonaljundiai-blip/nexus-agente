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

## Estado aplicado — não repetir instalação

As duas estruturas foram instaladas uma única vez no PG18 TESTE.
Recibo: https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/285#issuecomment-6934407843 .
O readback autenticado pela role V6 confirmou identidade/ACLs e as quatro
tabelas inicialmente vazias. SCHEMA_REVIEW_ONLY.sql é histórico de revisão;
não executá-lo novamente. Para conferir instalação existente, usar somente
SELECT/checagens de ACL, sem CREATE SCHEMA, migração ou troca de senha.

O DSN privado V6 foi salvo no serviço de Agenda e o código da separação
foi implantado no SHA 7a7b1210d328154ecd5609745e4a5e9ce4911c66,
deploy dep-dbtqesuk1f9s739f0ctg. A leitura real pós-deploy funcionou.

A CLI scripts/v6_write_enrollment_policy_once.py foi executada uma vez,
retornando V6_ENROLLMENT_ONLY_POLICY_COMMIT_ACK. Readback READ ONLY pela role
V6 confirmou política única válida por24h, enrollment/consent=true e
CREATE/refresh/cancel/reschedule=false. Não repetir a CLI nem sobrescrever
essa política. O consentimento Google WRITE passou a política e o callback
reconheceu armazenamento da credencial V6. Recibo:
https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/285#issuecomment-6934688574 .

As duas chaves e o JSON de vínculo usados temporariamente no worker foram
retirados de seu Environment após uso. O worker foi suspenso. Nenhum token
legado foi decriptado ou copiado, nenhuma política legada foi renovada e nenhum
evento Calendar foi criado.

## Próximos passos operacionais

1. Preservar journal/fences V5 e conferir separação Meta/linha/webhook.
2. Compor executor privado V6 com os provedores autenticados e autorização
   explícita de CREATE na agenda de teste após as escolhas do paciente.
3. Executar E2E consentido: dois cliques, banco, Calendar readback, RECEIPT e
   confirmação final, sem repetir CREATE/POST em resultado incerto.

Schema instalado e credencial armazenada não demonstram E2E nem autorizam
CREATE. A revisão independente de segurança da PR continua pendente.

## Validação local

PYTHONPATH=nexus_integrado:nexus_integrado/tests:tests python -m unittest
test_google_oauth_write_intents_pg test_google_oauth_write_vault_pg
test_v6_google_write_isolation test_v6_login_only_wsgi -q

49 testes passaram: transações simuladas, criptografia real AES-GCM,
duplicidade, commit incerto, replay cruzado, DSN/ACL e dispatch sem fallback.
Isso não constitui validação no PostgreSQL real nem E2E.
