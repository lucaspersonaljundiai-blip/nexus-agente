# Remarcação e cancelamento com journal e outbox PostgreSQL

Este relatório descreve a etapa de 29 casos validada em `f6e9ede`.
O builder atual também executa a composição de confirmação; veja
[o relatório da extensão](MORPHEUS_BOOKING_CHANGES_CONFIRMATION_20261023.md)
para a seleção atual, permissões adicionais do schema de piloto e limites.

Entrega operacional Morpheus para a issue #46, em branch isolada da composição
`646d6fee1f3a8ff44c634b2ab9305314aa01408c`. O novo código não está publicado no
serviço Render. Nenhum módulo Skynet/Trinity ou candidato Calendar foi alterado.

**Validação atual: 29/29 PASS, zero erros, falhas ou skips**, executada em
23/10/2026, 17h58m18s–17h59m15s de Brasília. Schema removido, PostgreSQL e VM
encerrados. Esta extensão parte do journal `921a499293062cfc9a22327a336805721e1f2604`,
preserva seus 19 casos e acrescenta dez casos de outbox. A evidência histórica
dos 19 casos permanece nos arquivos anteriores; a nova evidência usa o sufixo
`morpheus-booking-changes-outbox-20261023`.

## Problema e comportamento

O candidato Calendar existente realiza uma tentativa de remarcação/cancelamento,
mas exige que o chamador faça claim durável e persista o resultado antes de
notificar. O novo `morpheus_booking_changes.py` acrescenta esse registro para
fixtures sintéticas, com conexão injetada e modo `synthetic-only` obrigatório.

Uma operação grava a intenção imutável antes de chamar o candidato. O claim
confere clínica, agenda, profissional, unidade, evento, versão e reserva ativa.
Cancelamento exige também o intervalo original exato. Repetição da operação ou
mudança no seu conteúdo não produz nova tentativa de escrita.

Um lock transacional por clínica/agenda/profissional/unidade serializa a consulta
de sobreposição. A reserva original continua ocupada; o destino da remarcação
fica ocupado pelo journal enquanto o estado for claimed/unknown. Somente o
resultado confirmado e persistido permite mover/liberar os intervalos. Isso
coordena os participantes deste journal, não escritores externos ao protocolo.

Se o ACK de um commit se perder, o chamador recebe unknown e não pode confirmar
ao paciente nem repetir a escrita. Recuperação aceita a mesma intenção e chama
apenas `reconcile()`. Um resultado divergente após escrita ambígua mantém as duas
reservas; cancelamento ambíguo exige revisão. A extensão de outbox permite ler
um resultado aplicado e persistido após perda da resposta do commit, sem
repetir escrita Calendar. Isso não confirma envio nem entrega de mensagem.

## Outbox transacional de resultados

`finish()` agora grava, na mesma transação, estado aplicado, revisão da reserva
e linha em `morpheus_changes_v1.applied_events`. Falha no INSERT do evento
reverte os três efeitos. Não há supressão de conflito que possa ocultar um
evento ausente. Resultados unknown, rejected e conflict não criam eventos.

`applied_event(intent)` usa uma conexão injetada, clínica vinculada e a mesma
intenção imutável para recuperar o resultado. Retorna `AppliedChange`, com
revisão, ETag resultante (nulo para cancelamento) e `event_key` SHA-256 estável
para deduplicação posterior. A consulta não chama provedores, não altera o
registro e não faz claim de envio. Leituras repetidas retornam o mesmo evento.

A revisão avança apenas quando uma alteração aplicada é persistida. Uma nova
alteração pendente ou desconhecida bloqueia a leitura do resultado anterior
como confirmação atual. Uma revisão posterior também bloqueia essa leitura;
as linhas históricas são preservadas. A conta de aplicação do laboratório
recebe SELECT/INSERT na outbox, sem UPDATE/DELETE. Essa configuração de
permissões é da fixture, não uma migração de produção nem isolamento por RLS.

O adapter de confirmação deverá fornecer a intenção original, verificar
identidade/consentimento e revalidar revisão ao fazer claim durável de envio.
Existe uma janela entre esta consulta e um envio futuro; esta leitura sozinha
não elimina corrida com nova alteração. O adapter também deverá usar a chave
estável na deduplicação e vincular o recibo assinado do provedor. Nenhum desses
passos de envio foi ligado ou executado nesta extensão. Não há polling,
consumo de fila, lease, destinatário, mensagem pronta ou garantia de exactly-once.

## Testes e isolamento

A suíte `scripts/morpheus_booking_changes_pg_suite.py` executa PostgreSQL real
com transporte Calendar fictício. A reserva inicial é uma fixture administrativa
que representa um evento previamente confirmado; não comprova sua criação real.

Os 19 casos originais cobrem:

- remarcação seguida de cancelamento, visibilidade do claim em outra conexão;
- quatro tentativas simultâneas na mesma reserva, um único PATCH;
- duas reservas disputando intervalos sobrepostos, um único claim;
- confirmação recusada, versão antiga, clínica errada e intervalo de cancelamento errado;
- retenção dos intervalos original/proposto em resultado desconhecido;
- recuperação somente leitura após perda de resposta e falha no commit final;
- cancelamento com ACK perdido sem liberação ou DELETE repetido;
- falhas antes/depois dos commits de claim e conclusão;
- intenção alterada, evento errado, conflito de versão e duas clínicas;
- restrição de DDL da conta de aplicação e modo explícito;
- escrita aplicada, ACK perdido e leitura divergente conservando as reservas.

Os dez novos casos comprovam:

- leitura do evento por novas conexões após ACK final perdido em remarcação;
- a mesma recuperação em cancelamento, sem repetir DELETE;
- INSERT da outbox negado pelo PostgreSQL revertendo reserva, revisão e resultado;
- invisibilidade do resultado/evento antes do commit para outra conexão;
- quatro finalizadores concorrentes produzindo um único evento e revisão;
- ausência de eventos para resultados não aplicados;
- leitura condicionada à intenção exata e clínica correta;
- cancelamento posterior invalidando a confirmação antiga e preservando histórico;
- alteração pendente/unknown bloqueando o evento anterior até resolução;
- chave distinta entre clínicas com os mesmos IDs e proibição de UPDATE/DELETE.

Execução na VM local do laboratório #70/#71: PostgreSQL 16.15, Python 3.12.14,
psycopg 3.3.6, usuário de sistema UID 1000. Sem NIC, diretório compartilhado ou
porta publicada. Somente socket Unix privado. Guardas verificam marcador,
opt-in, ausência de configurações PG ambientes, PG16 e conta sem SUPERUSER,
CREATEDB, CREATEROLE, REPLICATION ou BYPASSRLS. DDL usa conta de fixture;
aplicação usa permissões SELECT/INSERT/UPDATE no journal e SELECT/INSERT na
outbox. Isto não implementa RLS.

O manifesto fixa seis fontes: quatro arquivos existentes conferidos com a base
e os dois arquivos novos. O builder verifica todos antes de preparar a VM.
A suíte exige contagem exata de 29 e zero skips; verifica schema removido, encerramento
normal do PostgreSQL e término da VM. Horários, resultado final, imagem e versões
estão no JSON de evidência; resultados individuais estão no log.

## Reprodução

Prepare os artefatos QEMU/PG/Python conforme o PR #70. Da raiz desta branch:

```sh
python tools/build_morpheus_booking_changes_vm.py \
  --base-guest /tmp/nexus-pg-lab/image/guest \
  --package-root /tmp/nexus-pg-lab/root \
  --source-root . \
  --source-manifest tools/morpheus_booking_changes_sources.json \
  --dependencies /tmp/nexus-operator-dependencies \
  --output /tmp/nexus-booking-changes-validation --run
```

O builder local deriva do executor sem NIC do PR #71, mantendo o lifecycle e
alterando apenas a seleção das novas fontes/suíte e a prova de limpeza específica.
Não chama nem altera runners GitHub-hosted ou workflows. A publicação é somente
branch/commit: o workflow herdado de pull_request poderia executar CI automática
ao abrir PR, por isso nenhum PR/dispatch foi solicitado nesta entrega.

## Limites para integração

As fontes não incluem conexão autenticada ao Google, consentimento, fluxo inicial
WhatsApp, integração do cadastro inicial, provisão pública de schemas ou worker.
Confirmação humana e disponibilidade no provedor permanecem dever do chamador,
através da guarda do candidato Calendar. `may_notify` indica somente commit de
resultado aplicado; não autoriza contato nem substitui consentimento, claim
de envio ou recibo. `AppliedChange` também não autoriza contato.

A VM usa RAM; fsync não comprova recuperação após queda do host. A recuperação
testada recria o objeto/consulta por novas conexões, não reinicia o processo de
produção. Claims incertos retêm capacidade e exigem reconciliação/revisão, sem
expiração automática de lease. A tabela de bookings é snapshot da fixture;
a integração com o armazenamento inicial de reservas precisa de adapter revisado.

O teste completo real Google/WhatsApp continua bloqueado no runtime apontado na
issue #46. Nenhuma evidência desta entrega promove esse gate. Sem credenciais
reais, Render, envio, evento real, merge, deploy, CI ou custo novo.

Reverificação somente leitura em 23/10/2026, 20h59 UTC: `/healthz` retornou 200;
`/oauth/google/status` retornou 503, `oauth_host_configuration_required`,
`google_connected=false`, `production_ready=false`. O último deploy segue LIVE
em `0866cc940b6fa4799b2cd61ae2a1dfcb60d003bd`. Os testes desta branch não são
evidência de execução da jornada nesse serviço.
