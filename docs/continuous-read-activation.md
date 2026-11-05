# Ativacao administrativa de READ continuo no LAB

## Estado comprovado

Codigo de suporte implantado: `1ead430c48ad42d155bc3d1e9cb04b88441e7af3`.
Deploy `dep-dblte908v5cc73cs7dcg` LIVE; commit e blob da policy conferidos na
nova instancia. Pagina READ HTTP 200. Isso nao comprova Google READ.

A inspecao sanitizada de `NEXUS_META_POSTGRES_DSN` no WEB LAB retornou:
admin_dsn_present=true, admin_target_correct=true, admin_host_private=true,
admin_principal_distinct=false. Portanto a variavel conhecida aponta para a
conta runtime restrita; nao e um canal administrativo valido para esta escrita.
Nenhum segredo foi exposto, nenhuma tentativa de UPDATE foi feita.

O servico `nexus-private-custodian-prep` foi identificado SUSPENDED. Nao foi
iniciado ou alterado. Seu build/start e sua missao de manutencao finita nao
equivalem a aprovacao para ativar uma policy sem vencimento. Nao retomar esse
servico apenas para obter um Shell ou aproveitar credenciais.

## Procedimento preparado, ainda nao executado

`private_maintenance/activate_continuous_read.py` usa somente contexto privado
administrativo fornecido expressamente pelo operador autorizado. Nao procura
arquivos de segredos, nao le conexoes de outros servicos e nao faz fallback
para DSNs da aplicacao. A conexao usa TLS e timeouts e deve ser dona da tabela,
com session_user=current_user, banco/host privados exatos e principal distinto
do runtime. `NEXUS_GOOGLE_POLICY_ADMIN_DSN` e apenas o nome exigido no ambiente
do processo administrativo: NAO configurar essa credencial no WEB LAB.

As chaves e o binding atuais devem ser fornecidos nesse mesmo processo por
mecanismo privado ja autorizado. Nao copiar valores para chat, GitHub, argv,
historico de terminal ou logs. Se nao houver esse contexto, parar com BLOCKED.
O programa nao fornece identidade, segredos, permissao nem consentimento.

Padrao, somente inspecao (SET TRANSACTION READ ONLY e rollback):

    python private_maintenance/activate_continuous_read.py

Somente depois de revisao do SHA exato, autorizacao do responsavel para a
ativacao e registro auditavel da ordem de consentimento continuo:

    python private_maintenance/activate_continuous_read.py --execute-approved-until-revoked

Antes da execucao, operador confirma no controle Render que o codigo compativel
esta LIVE e mantem exclusao de outros administradores durante a operacao. O
executor nao inicia/paralisa servicos, nao prova drain, nao faz OAuth e nao
habilita WRITE. Nao altera a permissao da conta runtime.

O executor limita a transacao a uma policy do binding configurado, valida
envelope/vinculo/flags e exige validade finita encerrada (ou retorna ja continua,
sem nova escrita). Usa SELECT FOR UPDATE, compare-and-swap da preimagem e
UPDATE exclusivo de valid_until para infinity. A revisao deve aumentar pelo
trigger existente. Confere flags/envelope e custodia no readback antes do COMMIT.
Se falhar antes do COMMIT, solicita rollback e reporta sua incerteza se houver.
ACK de COMMIT incerto nunca gera retry ou alegacao de rollback.

Depois de COMMITTED, registrar somente status sanitizado e SHA do executor;
conferir vigencia em leitura privada nova e realizar uma verificacao controlada
pela interface normal do NEXUS. Somente read_confirmed=true comprova Google READ.
O registro de evidencia e a autorizacao devem seguir a trilha administrativa
auditavel da clinica; este programa nao cria uma trilha de auditoria no banco.

## Validacao e limites

    python -m unittest discover -s nexus_integrado/tests -p test_activate_continuous_read.py -v

11 unittest locais PASS com conexao SQL simulada e AES-GCM real/chaves ficticias.
Nao sao PostgreSQL de escrita real, CI, aprovacao de seguranca independente,
provisionamento nem E2E. A SQL de mutacao ainda precisa validacao/revisao antes
do uso administrativo. Nao ensaiar UPDATE/ROLLBACK no LAB: o trigger pode
consumir revisoes de sequencia mesmo com rollback.

Bloqueio operacional atual: contexto administrativo privado autorizado ausente.
Nenhuma alteracao de estado no LAB realizada na preparacao deste procedimento.
