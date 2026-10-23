# Composição PostgreSQL com sender e webhook publicados

Em **23/10/2026, 16:30:18–16:30:46 de Brasília**, passaram **13 testes com
PostgreSQL 16.15 real**, zero falhas, erros ou pulados. Quatro testes adicionais
dos guardas do runner também passaram. A VM foi encerrada, a porta 55443 ficou
fechada e a consulta final encontrou zero esquemas de fixture.

## Fontes preservadas

Base integral: HEAD laboratório `c2d1646eef5079707abad11f86fe20a087cea07c`.
Sender, webhook WSGI, parser/HMAC, ledger e persistência familiar vêm dessa base
sem alterações. Não se aplicou o patch antigo de correlação nem os adaptadores
isolados de bb15a89 ao runtime. Os testes usam a vinculação já feita pelo sender
publicado e recebem os status através de `meta_webhook_wsgi.application`.

Seis arquivos foram copiados byte a byte da composição #65
`ed1396edf5c4d421d163b4da83f135f1fffdc305`: coordenador, adapter, store PG,
migração de teste, CalendarWriteCandidate do #64 e sua fixture de testes.
Isso apenas disponibiliza os candidatos para a suíte; não conecta novas rotas
nem altera o serviço. O builder QEMU do #68/c24cbaf foi copiado sem mudanças,
com crédito Trinity/Work; o runner adapta a capacidade já executada em 18fdc50.

O manifesto confere 314 blobs locais antes da execução: 306 arquivos Python/SQL
da base, seis candidatos/fixtures, a suíte nova e o builder. Não equivale a
executar todas as suítes desses arquivos. Os 467 blobs-base permanecem intactos.

## O que os treze casos verificam

- Reserva confirmada no PG, chamada Calendar fictícia, resposta única e recibo
  assinado correlacionado pelo sender/webhook publicados.
- Repetição do agendamento não repete a mutação nem a resposta.
- Duas reservas concorrentes para a mesma chave de horário têm um vencedor;
  somente ele chama o Calendar fictício e prepara a resposta.
- Expiração e recusa da confirmação impedem a mutação.
- Perda simulada da confirmação do Calendar é reconciliada sem repetir POST;
  resultado impossível de reconciliar fica unknown, sem confirmar ao paciente.
- Perda da confirmação do commit da reserva impede chamar o provedor.
- Falha de commit da finalização ou perda de seu ack impede a confirmação,
  mantendo estado consultável para reconciliação supervisionada.
- Assinatura inválida não confirma entrega.
- Recibo anterior à resposta reconcilia no sender publicado.
- Falha de commit do recibo retorna 503; replay assinado posterior confirma a
  entrega sem outro envio fictício.

Conexões PG independentes verificam que a reserva está gravada antes do POST
Calendar fictício, que sua finalização está visível antes de preparar a resposta
e que a tentativa de envio está gravada antes do HTTP Meta fictício. Não há
reescrita de dialeto SQL nem serialização SQLite. O runner verifica identidade,
major PG16, permissões da conta, fsync, synchronous_commit e full_page_writes.

## Reproduzir

Python 3.12 com dependências do runtime (psycopg, google-auth, cryptography),
QEMU/pacotes extraídos conforme #68 e a capacidade descrita em
[18fdc50](https://github.com/lucaspersonaljundiai-blip/nexus-agente/commit/18fdc50333b7057b38736bca6641b73270aeed94).
Nenhum serviço deve ser instalado no host. Use diretórios de saída novos.

```sh
python tools/build_trinity_pg_vm.py \
  --package-root /tmp/nexus-pg-packages --output /tmp/morpheus-booking-image
PYTHONPATH=tools python -m unittest test_morpheus_published_booking_vm -v
python tools/run_morpheus_published_booking_vm.py \
  --package-root /tmp/nexus-pg-packages --vm-dir /tmp/morpheus-booking-image \
  --output /tmp/morpheus-booking-result --opt-in morpheus-published-booking-qemu-v1
```

Evidências em `docs/evidence/morpheus-published-booking-pg-20261023.json` e
`morpheus-published-booking-pg-20261023-tests.log`. O manifesto fixa as fontes;
o resultado fixa hashes da imagem. A imagem usada é a mesma de 18fdc50,
revalidada por gzip/CRC. Bibliotecas do host participam do build; não se alega
reprodução bit a bit a partir apenas dos pacotes.

## Limites e próximo passo

**Não é E2E real de Meta/Google.** O grant Calendar, confirmação do paciente e
preparação do evento de resposta são fixtures; não se inicia com uma mensagem
real de paciente. HTTP de Meta/Calendar é substituído localmente, e sockets
Python são bloqueados durante a suíte. O PG real usa libpq e loopback para a VM
própria. Não há token real, envio externo, evento Calendar ou alteração Render.

O banco fica na RAM da VM: não prova recuperação após reinício/crash/perda de
energia. A concorrência cobre chave exata de horário, não intervalos sobrepostos.
Remarcação/cancelamento duráveis não foram compostos nesta execução. Não há
worker de recuperação; unknown conserva bloqueio. A conta SQL é dona do banco
descartável, sem SUPERUSER/CREATEDB/CREATEROLE/REPLICATION; não representa a
política de produção. A correção OAuth 19dde2d continua proposta separadamente,
não testada como consentimento real neste ensaio.

Estado consultado: novo deploy live `dep-dbdqlmfb9u1s73b6t780`, código 0866cc9,
terminado às 15:43:59 Brasília. Log privado das 15:43:56 indica OAuth desativado
e somente NEXUS_GOOGLE_BINDINGS_JSON ausente. A agenda dedicada já foi criada
conforme #46/6372649580; não foi recriada nem usada por esta suíte. Skynet mantém
provisionamento, vínculo e consentimento conforme diretriz #46/6372826278.

Próximo passo Morpheus: ampliar os cenários de retomada e remarcação/cancelamento
sobre os contratos revisados, e executar a validação real quando a integração
OAuth da Skynet estiver pronta. Nenhum gate E2E promovido; sem merge, deploy,
CI paga, dispatch, credenciais ou nova implementação concorrente de integração.
