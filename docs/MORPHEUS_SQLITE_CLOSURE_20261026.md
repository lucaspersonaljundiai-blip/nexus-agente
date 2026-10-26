# Fechamento determinístico SQLite — 26/10/2026

Aviso #79/6412787398; handoff local sanitizado #134/6412423849.
Código PR135 f82748085, também presente na composição 0f003bbb.
Correção na branch de revisão existente, filha de 4e54191; não integrada à PR135.

Problema reproduzido: initialize() e Store.__init__() usam context manager de conexão SQLite, que encerra transação sem fechar conexão. Mantendo referências reais no teste, quatro cenários mantiveram handles utilizáveis após retorno/exceção. Não se trata de prova de falha Windows nesta máquina Linux.

Correção mínima: contextlib.closing envolvendo a conexão, preservando o context manager transacional interno. O commit/rollback ocorre antes de close, tanto em sucesso quanto em falha. Nenhuma mudança de SQL/schema/validade/claim/bridge ou política de retry.

Antes: 4 testes focais FAIL (conexão ainda executava SELECT 1).
Depois: 11 testes PASS = 4 novos de lifecycle + 5 runtime originais + 2 regressões de expiração. Reexecução justificada pela alteração de produto no Store. Verificado schema commitado, rollback de DDL parcial em falha, preservação do arquivo de init falho, conexão em memória fechada em sucesso/falha e conexão readonly fechada.
Os testes preservam handles contra coleta de lixo e consultam conexões SQLite reais; sem DB fake.
Comando na branch:
python -B -m unittest -v tools.morpheus_lab.test_sqlite_closure analyst.operational.test_runtime tools.morpheus_lab.test_late_retry_readback tools.morpheus_lab.test_admission_expiry

Limites: validação Linux local, não Windows/desktop do titular, não PG/Render/Meta/Google nem servidor/chat autônomo. Nenhuma instalação, credencial, deploy ou custo.
Próximo: conciliar esta proposta com a cópia Windows preparada na outra sessão antes de aplicar, para não sobrescrever correção local equivalente; revisar e integrar pelos donos da PR.
Laboratório reconsultado c2d1646; deploy clínico live dep-dbeigrjncjis73ec1d1g/d7a1211.
