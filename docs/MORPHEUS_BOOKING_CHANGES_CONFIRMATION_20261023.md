# Confirmação de remarcação/cancelamento com emissor e recibos existentes

Extensão operacional Morpheus sobre `f6e9edecea05a98d1843160ccf96b6b5add0c68b`,
reservada na issue #46, comentário 6374930955. Implementação sintética isolada;
não está conectada ao runtime Render e não envia mensagens reais.

## Composição implementada

`morpheus_change_confirmation.dispatch_change_confirmation()` recebe intenção,
store vinculado à clínica, configuração sintética, destinatário e callback de
envio obrigatório. Não cria transporte, credencial, vínculo ou consentimento.
Os testes injetam o `send_prepared_reply_once` existente com seu HTTP simulado.

O adapter mantém o mesmo advisory lock do journal durante a leitura do evento
atual, projeção da confirmação e tentativa única do emissor. O lock é de sessão
para sobreviver ao commit da projeção; exige conexão dedicada, não um pool que
devolva conexões ainda abertas. O `finally` fecha a conexão inclusive em erros.
Os escritores de reservas deste protocolo usam a mesma chave e aguardam a
tentativa terminar. O limite de espera do banco continua ativo.

Antes da projeção, o adapter exige evento aplicado/current, vínculo da reserva
ao digest do contato e contato consentido no papel PAI do piloto. O emissor
reverifica consentimento, papel e suas chaves explícitas de ativação antes do
claim. A chave estável do outbox torna a projeção idempotente. Uma linha já
tentada, com outro destinatário ou outro texto não é reenviada nem sobrescrita.
Mensagem sintética inclui indicação de teste; remarcação usa horário UTC explícito.

O emissor existente faz seu próprio claim durável antes do HTTP e conserva sua
política de não repetir resultados ambíguos. Aceitação pela Meta é distinta de
entrega. Os testes passam recibos fictícios assinados pelo webhook existente,
que valida a assinatura e correlaciona clínica, contato, telefone de teste e
identificador do provedor com o evento. Não houve mudança em sender, ledger,
webhook, Calendar, OAuth ou módulos Trinity.

## Dependência de DDL encontrada

A primeira execução (45 casos) terminou com 11 erros e uma falha: o emissor e o
webhook chamam `install_schema()` no caminho operacional. PostgreSQL exige
CREATE no schema para `CREATE TABLE IF NOT EXISTS`, mesmo com tabelas já
instaladas. Isso foi observado com conta de aplicação sem CREATE, antes de
qualquer tentativa HTTP, e encaminhado à Skynet no comentário 6375025226.

A prova atual separa dois schemas descartáveis. `morpheus_changes_v1` permanece
sem CREATE para aplicação. `morpheus_confirmation_v1` contém as tabelas do piloto
e recebe CREATE limitado ao próprio schema para executar o código existente
sem modificá-lo. Não houve concessão no serviço Render ou em outro banco.
O caso 17 revoga essa permissão e exige bloqueio do sender antes de HTTP e 503
no ingresso de recibo, sem confirmação nem recibo persistido. Esta dependência
continua aberta: o titular deverá separar migração e verificação de schema da
operação antes de exigir conta somente DML nesse caminho.

## Validação

**46/46 PASS, zero falhas, erros ou skips**, em 23/10/2026,
18h24m53s–18h26m20s de Brasília; suíte em 59,060 s. PostgreSQL 16.15, Python
3.12.14, psycopg 3.3.6. Ambos os schemas removidos, PostgreSQL parado e VM
encerrada. O caso negativo confirma a dependência DDL descrita acima; o
resultado não significa que ela tenha sido corrigida nos módulos existentes.

A seleção inclui os 29 casos anteriores do journal/outbox e 17 novos casos:

- remarcação, envio único simulado e recibo assinado;
- remarcação seguida de cancelamento com recibos distintos;
- confirmação antiga já enfileirada bloqueada após cancelamento;
- alteração desconhecida sem fila ou envio;
- vínculo, consentimento e papel obrigatórios, inclusive revogação antes do sender;
- ACK perdido na projeção, sem duplicar a mensagem;
- falha antes do commit do claim de envio, sem HTTP;
- ACK perdido após claim de envio, sem repetição;
- resposta do provedor perdida, sem reenvio ou entrega inventada;
- recibo que chega antes da resposta e é correlacionado depois;
- assinatura inválida e duplicação de recibos;
- quatro dispatchers concorrentes, uma tentativa no provedor fictício;
- nova alteração aguardando a tentativa de envio;
- exceção no callback liberando o lock;
- falha ao gravar vínculo do recibo, sem entrega ou retry indevido;
- projeção divergente não sobrescrita;
- dependência de CREATE do emissor/webhook e bloqueio sem essa permissão.

114 fontes fixadas por Git blob, incluindo 109 módulos existentes do pacote,
o teste original Calendar e quatro arquivos Morpheus do journal/adapter e
suas suítes. As fontes executadas são comparadas com as fontes
publicadas. Conta SQL sem SUPERUSER, CREATEDB, CREATEROLE, REPLICATION ou
BYPASSRLS; permissão CREATE restrita ao schema descartável do piloto, como acima.
VM sem NIC, porta de host ou diretório compartilhado; UID 1000 e socket Unix
privado. Nenhum provedor real acessível durante os testes.

## Reprodução

Prepare os mesmos artefatos PG/QEMU/Python do laboratório #70/#71. Na raiz:

```sh
python tools/build_morpheus_booking_changes_vm.py \
  --base-guest /tmp/nexus-pg-lab/image/guest \
  --package-root /tmp/nexus-pg-lab/root \
  --source-root . \
  --source-manifest tools/morpheus_booking_changes_sources.json \
  --dependencies /tmp/nexus-operator-dependencies \
  --output /tmp/nexus-change-confirmation-validation --run
```

O runner exige 46 casos, zero skips e remoção dos dois schemas; não aciona
GitHub Actions. JSON/log estão em `docs/evidence/morpheus-booking-changes-confirmation-20261023*`.

## Limites e próxima integração

Reserva inicial, vínculo ao contato e consentimento são fixtures administrativas.
O fluxo de autenticação de paciente/operador, consentimento Google e Calendar
real continua fora desta prova. O adapter só cobre o contato PAI do piloto; não
implementa comunicação ao médico, agendamento inicial, templates Meta aprovados,
janela de mensagens, fuso da clínica ou um worker de consumo.

A exclusão depende da conexão que detém o lock continuar viva e de todos os
escritores seguirem este protocolo. Não foi testada perda dessa conexão durante
HTTP, queda do host ou takeover de worker. Um worker de produção precisa tratar
essas falhas com estado/fencing durável; não basta promover este adapter.
O lock serializa tentativas, não a ordem de entrega nos aparelhos. Escritores
externos Calendar e chamadas diretas ao sender fora deste adapter não estão
coordenados. Uma confirmação antiga ainda queued não deve ser enviada por um
worker genérico que ignore a verificação da revisão.

Não há retry automático, garantia de exactly-once, RLS, aprovação independente,
merge ou deploy. As falhas de permissão encontradas não foram atribuídas ao
runtime remoto: o perfil SQL daquele serviço não foi alterado nem presumido.
O gate real Google/WhatsApp permanece separado desta validação local.

Reverificação remota somente leitura em 23/10/2026, 18h25 BRT: `/healthz`
retornou 200; `/oauth/google/status` retornou 503 com
`oauth_host_configuration_required`, `google_connected=false` e
`production_ready=false`. Último deploy consultado permanece LIVE em
`0866cc940b6fa4799b2cd61ae2a1dfcb60d003bd`.
