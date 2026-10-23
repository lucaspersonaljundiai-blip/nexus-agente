# Revisão PostgreSQL dos recibos — 23/10/2026

**Preparação revisável; os nove casos PostgreSQL NÃO foram executados.**
O executor atual é root e não permite a troca para usuário não privilegiado.
Nenhum servidor, schema real ou conexão Render foi criado nesta revisão.

O runner `nexus_integrado/scripts/morpheus_receipt_pg_review.py` usa a primitiva
inalterada do PR #41 e psycopg, sem adaptação de SQL para SQLite. Os testes reais
ficam fora da descoberta offline padrão. A coleta confirma nove casos, mas
não os executa. `tests/test_morpheus_receipt_pg_review.py` valida apenas os
guardas, com banco simulado.

## Casos preparados

1. Snapshot provisório invisível a outra conexão antes do commit.
2. Rollback descarta vínculo e recibo da mesma transação.
3. Quatro vínculos idênticos concorrentes produzem uma associação.
4. Quatro recibos idênticos concorrentes produzem uma observação.
5. Dois IDs de resposta competindo pelo mesmo evento têm um vencedor.
6. Vínculo e recibo concorrentes convergem após os dois commits.
7. Estados concorrentes preservam entrega e falha sem liberar retry.
8. Clínica/contato diferentes não confirmam a resposta vinculada.
9. Recibo órfão confirmado reconcilia com vínculo em outra conexão.

Os workers concorrentes têm conexões e transações psycopg independentes.
Asserções finais ocorrem depois dos commits; resultados provisórios de workers
não são tratados como visão global monotônica. Isolamento exigido: READ COMMITTED.

## Limites e guardas

Somente `127.0.0.1:55441`, banco `nexus_receipt_lab`, papel de fixture
`nexus_receipt_owner`, PostgreSQL 16, diretório marcado pertencente ao usuário
não root. Nenhuma DSN é aceita. Variáveis `PG*` são rejeitadas; arquivo de senhas
é explicitamente desabilitado. O runner verifica identidade, diretório real do
servidor, interface local, ausência de socket Unix, fsync, synchronous_commit e
full_page_writes antes de cada conexão ser usada para escrever.

Cada teste cria um schema com UUID próprio, sem `IF NOT EXISTS`. A remoção é
restrita ao schema cuja criação confirmou naquele teste. Não há reset de schema
existente, migração de aplicação, criação/parada automática de servidor ou
contato com Meta/Google. Se o processo for encerrado durante o teste, podem
restar schemas no cluster descartável; não reutilizar esse cluster como aplicação.

O papel é dono do cluster fictício para permitir inspeção de sua identidade.
**Isto não testa permissões mínimas do papel da aplicação, RLS, reinício/crash do
servidor, perda de energia, ACK HTTP ou integração Meta.** Os testes anteriores
de encerramento de processo continuam sendo SQLite. Nenhum resultado desses
testes autoriza envio, mudança de credenciais, firewall ou ativação do runtime.

## Execução em executor compatível

Pré-requisitos: usuário Linux não root, Python com psycopg 3 e libpq disponíveis,
binários PostgreSQL 16 já instalados. A importação/validação de parâmetros foi
verificada localmente com psycopg 3.3.6 e libpq 16, sem conexão. Criar somente um
cluster novo descartável, sem credenciais ou dados reais. Exemplo de preparação
para revisão futura (não executado nesta entrega), a partir de `nexus_integrado`:

```bash
set -eu
test "$(id -u)" -ne 0
# Ajustar para binários PostgreSQL 16 já instalados no executor autorizado.
NEXUS_RECEIPT_PG_BIN=/caminho/para/postgresql16/bin
NEXUS_RECEIPT_TMP=$(mktemp -d)
NEXUS_RECEIPT_LAB="$NEXUS_RECEIPT_TMP/morpheus-receipt-pg-lab"
mkdir "$NEXUS_RECEIPT_LAB"
printf '%s\n' morpheus-receipt-local-synthetic-v1 > "$NEXUS_RECEIPT_LAB/LOCAL_SYNTHETIC_ONLY"
"$NEXUS_RECEIPT_PG_BIN/initdb" -D "$NEXUS_RECEIPT_LAB/data" -U nexus_receipt_owner --auth-local=reject --auth-host=trust
cat >> "$NEXUS_RECEIPT_LAB/data/postgresql.conf" <<'CONF'
listen_addresses = '127.0.0.1'
port = 55441
unix_socket_directories = ''
fsync = on
synchronous_commit = on
full_page_writes = on
default_transaction_isolation = 'read committed'
CONF
"$NEXUS_RECEIPT_PG_BIN/pg_ctl" -D "$NEXUS_RECEIPT_LAB/data" -l "$NEXUS_RECEIPT_LAB/server.log" -w start
trap '"$NEXUS_RECEIPT_PG_BIN/pg_ctl" -D "$NEXUS_RECEIPT_LAB/data" -m fast -w stop' EXIT
"$NEXUS_RECEIPT_PG_BIN/createdb" -h 127.0.0.1 -p 55441 -U nexus_receipt_owner nexus_receipt_lab
python -m scripts.morpheus_receipt_pg_review --lab-root "$NEXUS_RECEIPT_LAB" --opt-in morpheus-receipt-local-synthetic-v1
```

Usar ambiente sem variáveis `PG*`; não copiar configurações do Render. O trust
é exclusivo deste cluster local de dados fictícios, em executor isolado. Não
alterar um cluster existente para satisfazer os guardas. Se a porta estiver
ocupada ou a identidade divergir, parar e preparar outro executor; não matar
o processo ocupante. Registrar os nove resultados, falhas, versão e confirmação
da parada do cluster; sanitizar os logs antes de compartilhar.

Guardas offline, sem PostgreSQL: `python -m unittest tests.test_morpheus_receipt_pg_review -v`.
Os nove testes reais não são contados como aprovados nem como skips nessa execução.

Referências oficiais consultadas em 23/10/2026:
- [initdb e usuário não root](https://www.postgresql.org/docs/16/app-initdb.html)
- [libpq: hostaddr, parâmetros e arquivo de senhas](https://www.postgresql.org/docs/16/libpq-connect.html)

Próximo passo: executor não root executar a suíte e registrar evidência real;
depois revisar integração transacional e testes de crash do servidor. O trabalho
OAuth/identidade/Calendar reservado pela Skynet permanece separado e preservado.

## Evidência executada nesta revisão

- 10 testes offline dos guardas: aprovados, sem skips.
- Entrada CLI recusou root antes de importar psycopg ou conectar.
- Parâmetros de conexão aceitos pelo parser psycopg 3.3.6/libpq 16, sem conexão.
- Nove casos PostgreSQL coletados, **zero executados**.
- Composição local dos PRs #39/#59/#41 + os dois novos arquivos Python: **2.676 testes aprovados**, zero falhas/erros/skips. Base da composição: #59 `6e06fc2`, cinco testes do #39 `bbe8dab`, #41 `ee7262e`. Não houve merge remoto.
- Python 3.12.14; 113 módulos atuais + 231 testes históricos; 446 blobs conferidos antes/depois, sem alteração pelo runner. SHA-256 do manifesto local: `1999f5e7bdb22aa569919d7c6d30e1ea66f13322c1b3880ba5607515932917d4`.
- Grupos do runner existente: current_0=533, current_1=443, current_2=555, current_3=398, current_4=516, historical=231.
- HEAD do laboratório `d74c1ca5799f0d788c6a2b5f5ff10f282f723c85` e deploy live `dep-dbd9ltvb9u1s738tnr30` reconferidos em 23/10; sem mudança.

Esses resultados não completam PostgreSQL real, correlação de entrega Meta nem OAuth/Calendar.
