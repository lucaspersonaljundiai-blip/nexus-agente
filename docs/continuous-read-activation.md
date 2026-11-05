# Ativacao administrativa de READ continuo no LAB

## Estado comprovado

Codigo de suporte implantado: `1ead430c48ad42d155bc3d1e9cb04b88441e7af3`.
Deploy `dep-dblte908v5cc73cs7dcg` LIVE; commit e blob da policy conferidos na
nova instancia. Pagina READ HTTP 200. Isso nao comprova Google READ.

A inspecao sanitizada de `NEXUS_META_POSTGRES_DSN` no WEB LAB retornou:
admin_dsn_present=true, admin_target_correct=true, admin_host_private=true,
admin_principal_distinct=false. Portanto a variavel conhecida aponta para a
conta runtime restrita; nao e um canal administrativo valido para esta escrita.
Essa conexao permanece restrita; o executor administrativo nao reutiliza sua
identidade nem altera seus privilegios.

Em 05/11/2026, o executor revisado no commit
`1bad3b05c53cb0a7e094439153519484b701cc4e` retornou primeiro
`INSPECTED_EXPIRED_READY_FOR_REVIEW` e depois
`COMMITTED_CONTINUOUS_READ_ONLY`. Uma conexao runtime independente confirmou
`live_commit_ok=true`, `continuous_read_policy_ok=true` e
`runtime_still_readonly=true`. O pgAdmin temporario permanece excluido.

A interface exigiu renovacao normal da sessao do operador. Apos login aceito,
o check passou da policy e falhou em `stage=vault`. Diagnostico privado
confirmou token existente, envelope/binding/escopos validos e acesso expirado.
A recuperacao posterior usou os executores revisados no commit
`50bf80725b1ad85971ca90c613a343f6b1a149ec`, sem novo deploy. A fence antiga
`UNKNOWN`, vencida e sem operacoes, foi encerrada em uma transacao com recibo
privado somente de acrescimo. Retornos: `COMMITTED_CLOSE_ONLY_READBACK_REQUIRED`
e, em conexao independente, `VERIFIED_CLOSE_ONLY_NOT_OPERATIONAL`. Somente
`fence.state` mudou; o resultado historico permanece
`INDETERMINATE_NOT_REPLAYED`. Nenhuma operacao antiga foi repetida.

Em seguida, uma unica renovacao do grant READ existente retornou
`COMMITTED_REFRESHED_EXISTING_READ`. A credencial cifrada foi atualizada por
compare-and-swap, preservando binding, escopos e data de criacao. Nao houve
novo consentimento, permissao WRITE, alteracao de privilegio runtime ou START.
Em 05/11/2026 as 02:58:45 UTC, `POST /operator/calendar/read/check` retornou
HTTP 200 e a interface confirmou: "Leitura concluida para as proximas 24 horas:
0 bloqueio(s). Isso nao confirma vagas." Isso comprova Google READ naquele
instante; nao comprova vagas, agendamento ou o piloto completo.

Validacao local focada: 50 testes PASS (15 ativacao, 20 refresh e 15 close).
Nao equivale a suite geral verde nem a revisao humana externa. Os executores
foram revistos por agentes separados da mesma sessao. A policy READ permanece
valida ate revogacao, mas o access token Google continua com prazo finito.
Renovacao automatica ainda nao foi instalada; este resultado nao garante
continuidade apos o vencimento do token. O proximo trabalho e integrar e
revisar essa renovacao no servico existente, antes de qualquer deploy.

Inventario Render apos o teste: apenas os quatro servicos preexistentes;
pgAdmin ausente e custodian suspenso. Nenhum recurso novo foi contratado.
Uso proporcional anterior do pgAdmin pode ainda aparecer na fatura; seu
valor final nao foi confirmado. Custos dos servicos preexistentes continuam.

O servico `nexus-private-custodian-prep` foi identificado SUSPENDED. Nao foi
iniciado ou alterado. Seu build/start e sua missao de manutencao finita nao
equivalem a aprovacao para ativar uma policy sem vencimento. Nao retomar esse
servico apenas para obter um Shell ou aproveitar credenciais.

## Procedimento administrativo

`private_maintenance/activate_continuous_read.py` usa somente contexto privado
administrativo fornecido expressamente pelo operador autorizado. Nao procura
arquivos de segredos, nao le conexoes de outros servicos e nao faz fallback
para DSNs da aplicacao. A conexao usa TLS e timeouts, banco/host privados exatos
e principal distinto do runtime. O usuario efetivo deve ser o proprietario da
tabela. O modo administrativo privado original exige session_user=current_user;
o modo Shell revisado verifica o mapeamento especifico descrito abaixo.

`NEXUS_GOOGLE_POLICY_ADMIN_DSN` continua sendo uma opcao exclusiva de um
processo administrativo privado. NAO salvar essa credencial nas variaveis de
ambiente, arquivos de segredos ou configuracao persistente do WEB LAB.

As chaves e o binding atuais devem ser fornecidos nesse mesmo processo por
mecanismo privado ja autorizado. Nao copiar valores para chat, GitHub, argv,
historico de terminal ou logs. Se nao houver esse contexto, parar com BLOCKED.
O programa nao fornece identidade, segredos, permissao nem consentimento.

## Excecao revisada: Shell existente, sem nova despesa

O usuario solicitou concluir a ativacao sem criar recursos pagos. A alternativa
revisada usa o Shell da instancia WEB LAB ja em execucao, depois de reconferir
o commit LIVE confiavel acima e o codigo exato do executor. Nao cria servico,
job ou shell efemero cobrado; nao retoma o custodian; nao altera a allowlist
publica do banco, o deploy ou os privilegios da conta runtime.

O login deve corresponder exatamente ao usuario administrativo conferido no
painel Render e fixado no executor; current_user deve ser o proprietario
conferido e tambem fixado no executor. Se session_user e current_user diferirem,
o executor exige associacao MEMBER e permissao SET do login para o proprietario,
sem executar SET ROLE nem conceder privilegios. Essa verificacao admite o
mapeamento legitimo de credenciais gerenciadas pelo Render, que preserva o
proprietario original apos rotacao.

Nesse modo, um processo administrativo de curta duracao recebe somente a senha
por getpass em terminal sem eco. Antes de solicitar a senha, deve desabilitar
core dumps e a possibilidade de dump do processo, conferindo que essas protecoes
estao ativas. Se a protecao ou o terminal sem eco nao estiverem disponiveis,
deve bloquear; GetPassWarning nao pode permitir fallback para entrada com eco.
Host, banco e login conferidos nao incluem a senha. A senha nao e passada em
argv, variavel de ambiente, arquivo, historico, chat, GitHub ou saida de logs.

As chaves e o binding ja disponiveis na instancia sao usados pelo proprio
processo para a validacao criptografica, sem exportacao. O processo conserva
os controles de identidade, TLS, transacao, vinculo e readback descritos aqui;
nao atribui privilegios administrativos ao servidor web ou a sua conta de banco.
Ao terminar, fecha a conexao e encerra o processo; referencias temporarias a
senha no navegador tambem devem ser descartadas, sem alegar apagamento seguro
de toda copia em memoria.

Limite reconhecido: um processo curto no mesmo servidor nao equivale a
isolamento de seguranca forte em relacao a outros processos locais. As protecoes
de dump reduzem a exposicao, mas nao protegem contra um host comprometido ou um
operador com privilegios suficientes. A excecao exige o servidor confiavel e
ausencia de indicios de comprometimento; nao autoriza uma credencial
administrativa permanente no WEB LAB.

Esta rota substitui a exigencia anterior de um servico administrativo separado
apenas para esta manutencao delimitada. A ativacao real da policy foi confirmada
acima; a leitura operacional do Google permanece uma verificacao separada.

## Execucao e verificacao

Shell existente, somente inspecao (SET TRANSACTION READ ONLY e rollback):

    python private_maintenance/activate_continuous_read.py --render-shell-password

No mesmo modo, a escrita requer tambem a opcao explicita de execucao:

    python private_maintenance/activate_continuous_read.py --render-shell-password --execute-approved-until-revoked

As duas chamadas solicitam a senha sem eco; nenhuma senha acompanha o comando.
Sem a opcao de Shell, permanece o modo administrativo privado original:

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

15 unittest locais PASS com conexao SQL simulada e AES-GCM real/chaves ficticias.
Nao sao PostgreSQL de escrita real, CI, aprovacao de seguranca independente,
provisionamento nem E2E. A mutacao administrativa foi revisada e executada uma
vez, com COMMIT e readback independentes. Nao ensaiar UPDATE/ROLLBACK no LAB: o trigger pode
consumir revisoes de sequencia mesmo com rollback.

Rota sem novo recurso pago executada no Shell existente. Credencial, protecoes
e custodia foram verificadas no processo antes da mutacao. Nao houve deploy,
alteracao de allowlist, concessao de privilegio runtime ou inicio do custodian.
