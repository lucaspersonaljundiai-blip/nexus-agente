# Sete casos de recibos executados em PostgreSQL real

Em **23/10/2026, 15:30:09–15:30:27 de Brasília**, os sete casos preparados
em `bb15a892464f526f40482689a4d7cada1d4ae1e0` passaram com PostgreSQL **16.15**
nativo em uma VM QEMU TCG descartável: zero falhas, erros ou testes pulados.
Os testes e adaptadores originais permanecem byte a byte iguais à fonte GitHub.

## Evidência e alcance

1. Resposta e recibo confirmados ficam visíveis em outra conexão após commit.
2. Recibo anterior à resposta é reconciliado pelo vínculo posterior.
3. Falha SQL ao inserir a referência reverte também a mudança para accepted.
4. Commit efetivo seguido de perda simulada de sua confirmação permanece
   consultável; reaplicar o vínculo não duplica a referência. Não há envio HTTP.
5. Quatro transações com a mesma resposta convergem para uma referência.
6. Duas respostas concorrentes com IDs diferentes produzem um único vencedor.
7. Vínculo e recibo assinado concorrentes convergem para entrega correlacionada.

O runner consultou zero esquemas sintéticos restantes, encerrou a VM e verificou
a porta fechada. Cada conexão verificou banco, identidade SQL, ausência de
SUPERUSER/CREATEDB/CREATEROLE/REPLICATION, PostgreSQL major 16, isolamento
read committed e fsync/synchronous_commit/full_page_writes ligados.
A conta é proprietária do banco descartável e pode criar os esquemas de fixture;
isso não comprova uma política de privilégios mínimos para produção.

Quatro testes adicionais dos guardas passaram sem iniciar VM: opt-in incorreto,
variável PGHOST ambiente, imagem gzip corrompida e porta já ocupada.

## Reuso e isolamento

O builder `tools/build_trinity_pg_vm.py` foi reutilizado **sem alterações** do
[PR #68](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/68), commit
`c24cbafbc31e81ce4d887157c9c5c17d4fa697d7`, crédito Trinity/Work. O runner próprio
usa a fábrica pública da suíte; não modifica nem enfraquece os guardas da CLI
original, destinada a outro tipo de cluster. O manifesto fixa oito arquivos da
base e o builder. PostgreSQL roda como usuário não root no convidado; o host
não recebe instalação de serviço ou troca de permissões.

QEMU usa TCG, rede restrict=on e encaminhamento exclusivamente
127.0.0.1:55442. O runner não recebe DSN e não usa credenciais cloud. Os 19
pacotes foram conferidos contra os SHA-256 do índice apt local Ubuntu.
Bibliotecas e zoneinfo do host também compõem a imagem; não se alega build
bit a bit reproduzível a partir somente dos pacotes listados.

Houve uma tentativa inicial de bootstrap abortada antes de executar testes:
a imagem gzip local estava truncada. A VM foi encerrada e a porta fechada.
O runner agora verifica o stream gzip completo/CRC antes do boot. Uma imagem
nova íntegra produziu o resultado de sete casos registrado nesta evidência.

## Repetição

Linux x86_64, Python 3.12, psycopg 3.3.6 e pacotes extraídos conforme o manifesto
são necessários. Consulte o PR #68 para a preparação local dos pacotes; nunca
instale o banco como serviço no host. Na raiz deste checkout, com pacotes
conferidos em /tmp/nexus-pg-packages e diretórios de saída novos:

```sh
python tools/build_trinity_pg_vm.py \
  --package-root /tmp/nexus-pg-packages --output /tmp/morpheus-pg-image
PYTHONPATH=tools python -m unittest test_morpheus_receipt_vm -v
python tools/run_morpheus_receipt_vm.py \
  --package-root /tmp/nexus-pg-packages --vm-dir /tmp/morpheus-pg-image \
  --output /tmp/morpheus-pg-result \
  --opt-in morpheus-receipt-qemu-synthetic-v1
```

Resultados sanitizados: `docs/evidence/morpheus-receipt-vm-20261023.json`,
log individual `morpheus-receipt-vm-20261023-tests.log` e manifesto
`morpheus-receipt-vm-20261023-packages.json` no mesmo diretório.

## Limites e próximo passo

Dados exclusivamente fictícios, assinatura com segredo de fixture e resposta
Meta construída localmente. **Não é WhatsApp real, OAuth/Calendar real, teste do
serviço Render, composição completa do aplicativo ou durabilidade após crash,
reinício ou perda do host/VM.** O armazenamento da VM é RAM. Os adaptadores
isolados testados aqui são os do commit bb15a89, não os caminhos alternativos
recentemente publicados no runtime Render.

HEAD laboratório consultado nesta rodada: c2d1646; deploy live
dep-dbdo8r67bikc73eaeip0, código 0866cc9. Log privado de 23/10 15:23:50 Brasília
reconfirma smoke PG TEMP passed=true e external_sends=0, OAuth ainda desativado.
Isso é evidência separada, não execução desta VM e não aceite E2E.

Próximo passo: aplicar a mesma capacidade local à composição de reserva/Calendar
e reconciliar com os caminhos do runtime, mantendo a coleta de evidência real
Meta/OAuth separada. Sem novo PR, merge, deploy, dispatch de CI, custo cloud,
credencial, mensagem ou alteração da agenda nesta rodada.
