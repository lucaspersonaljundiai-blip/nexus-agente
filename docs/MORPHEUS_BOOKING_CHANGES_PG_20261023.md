# Remarcação e cancelamento com journal PostgreSQL

Entrega operacional Morpheus para a issue #46, em branch isolada da composição
`646d6fee1f3a8ff44c634b2ab9305314aa01408c`. O novo código não está publicado no
serviço Render. Nenhum módulo Skynet/Trinity ou candidato Calendar foi alterado.

**Validação final: 19/19 PASS, zero erros, falhas ou skips**, executada em
23/10/2026, 17h49m21s–17h50m00s de Brasília. Schema removido, PostgreSQL e VM
encerrados. A primeira rodada de 18 casos passou; o 19º caso acrescentou a
proteção de divergência após ACK perdido, e a suíte completa foi reexecutada.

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
reservas; cancelamento ambíguo exige revisão. Uma confirmação durável perdida
não recria notificação automaticamente: outbox e recibos continuam separados.

## Testes e isolamento

A suíte `scripts/morpheus_booking_changes_pg_suite.py` executa PostgreSQL real
com transporte Calendar fictício. A reserva inicial é uma fixture administrativa
que representa um evento previamente confirmado; não comprova sua criação real.

19 casos cobrem:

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

Execução na VM local do laboratório #70/#71: PostgreSQL 16.15, Python 3.12.14,
psycopg 3.3.6, usuário de sistema UID 1000. Sem NIC, diretório compartilhado ou
porta publicada. Somente socket Unix privado. Guardas verificam marcador,
opt-in, ausência de configurações PG ambientes, PG16 e conta sem SUPERUSER,
CREATEDB, CREATEROLE, REPLICATION ou BYPASSRLS. DDL usa conta de fixture;
aplicação usa permissões SELECT/INSERT/UPDATE. Isto não implementa RLS.

O manifesto fixa seis fontes: quatro arquivos existentes conferidos com a base
e os dois arquivos novos. O builder verifica todos antes de preparar a VM.
A suíte exige contagem exata e zero skips; verifica schema removido, encerramento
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
resultado aplicado; não autoriza contato nem substitui consentimento/outbox.

A VM usa RAM; fsync não comprova recuperação após queda do host. A recuperação
testada recria o objeto/consulta por novas conexões, não reinicia o processo de
produção. Claims incertos retêm capacidade e exigem reconciliação/revisão, sem
expiração automática de lease. A tabela de bookings é snapshot da fixture;
a integração com o armazenamento inicial de reservas precisa de adapter revisado.

O teste completo real Google/WhatsApp continua bloqueado no runtime apontado na
issue #46. Nenhuma evidência desta entrega promove esse gate. Sem credenciais
reais, Render, envio, evento real, merge, deploy, CI ou custo novo.
