# Trinity / P0 — exclusão compartilhada CREATE ↔ REMARCAÇÃO/CANCELAMENTO

**24/10/2026 — contrato de aceite proposto; não habilita owner, provedor ou piloto.** Base consultada: coordenação #44/#46, matriz #47, PR #87 e revisão Skynet em #87/6380935638. Escopos: Skynet = owner PostgreSQL/OAuth/Google/Meta/CREATE; Morpheus = ChangeStore, journal, remarcação/cancelamento/outbox e ensaios; Trinity = critério independente, vetores offline e parecer de evidência. Nenhum arquivo de Skynet/Morpheus é modificado aqui.

## Bloqueio técnico identificado por inspeção, sem corrida executada

Skynet, em `fix/skynet-google-contracts-20261024@668a9edd`, usa lock consultivo com chave JSON `['nexus-confirmed-create-v2', clinic_id, professional_id]` e lê sobreposições somente em `trinity_test_booking_claim` (CREATE). Sua migração é especificação não executada; consumidor default-off. Morpheus, conforme `docs/MORPHEUS_BOOKING_CHANGES_PG_20261023.md`, serializa por **clínica/calendário/profissional/unidade** e consulta seu próprio journal, retendo original e destino quando `claimed/unknown`. Mesmo que ambos passem isoladamente, **locks diferentes e projeções distintas permitem corrida CREATE versus REMARCAÇÃO**. Igualar apenas a chave do lock sem consultar uma ocupação autoritativa compartilhada também é insuficiente. Nenhum teste PG interfrentes foi executado nesta revisão.

## Contrato mínimo para revisão pelos titulares

1. **Recurso:** um profissional da mesma clínica é capacidade 1 entre calendários e unidades, até política explícita autorizar outra capacidade; vínculos de calendário/unidade continuam obrigatórios para autorizar a operação, mas não separam a exclusão temporal.
2. **Autoridade única:** todo CREATE, REMARCAÇÃO e CANCELAMENTO deve participar de um protocolo persistido compartilhado de lock **e** ocupação, na mesma autoridade transacional. Não criar segundo journal paralelo. O responsável técnico escolherá desenho/ACLs/migração; este documento não impõe implementação.
3. **Interseção:** janelas UTC meia-abertas `[start - buffer_before, end + buffer_after)`, incluindo buffers **assimétricos**; bordas expandidas exatamente adjacentes não conflitam. Entradas inválidas não podem virar alegação de vaga.
4. **Ocupação conservadora:** reserva aplicada ocupa origem; REMARCAÇÃO pendente/desconhecida ocupa **origem e destino**; CANCELAMENTO incerto conserva origem; CREATE confirmado/claimed/unknown conserva destino. Timeout, revogação, lease vencido e perda de ACK não liberam capacidade. Liberar após cancelamento/remarcação exige resultado e revisão duráveis, reconciliados; o consumidor Skynet atual retém linhas históricas por segurança e **não** fornece ainda a política de liberação.
5. **Transação:** verifique ocupação dos dois caminhos e persista o novo hold sem janela de corrida, antes de POST/PATCH/DELETE externo. Ao confirmar, persistir resultado/revisão/outbox de forma atômica, com leitura independente quando necessária; dúvida vira NO-GO, não sucesso.
6. **Autorização independente:** worker autenticado, delegação clínica vigente, escopo exato, política de escrita, fencing e confirmação durável são distintos de login de navegador, HMAC Meta ou comando criado pelo próprio worker. Não simular autorização humana.
7. **Falhas/recibos:** em resultado externo incerto, reconsultar apenas com a identidade original, sem reenvio cego; preservar holds. Notificação ao paciente/profissional só após prova de operação durável, outbox e vínculo de destinatário/recibo.

## Vetores e limite de prova

`tests/test_trinity_cross_lane_exclusion_contract.py` exercita **12 vetores sintéticos**: **7 conflitos esperados** e **5 não conflitos**, com a mesma clínica/profissional, reserva antiga 10h–10h30 UTC e destino 11h–11h30 UTC em 26/10/2026, buffers 5/10 min. Cobre destino/origem de remarcação pendente e unknown, cancelamento incerto, colisão só por buffer, destino já aplicado, liberação de origem **somente após commit aplicado**, identidades distintas e bordas exatas. Outros métodos verificam buffers diferentes, retenção de ambos os intervalos, chave de recurso e erro de identidade. As entradas de ocupação são **manualmente fornecidas**: PASS **não** comprova que ChangeStore, Skynet ou PostgreSQL persistem esses estados.

## Próxima prova, ainda não executada

**Skynet:** descrever o ponto de exclusão e a projeção comum ao owner CREATE e ao journal Morpheus, sem editar a implementação Morpheus unilateralmente; conservar default-off. **Morpheus:** revisar compatibilidade da própria frente e executar futuramente em PostgreSQL descartável autorizado dois workers simultâneos CREATE↔REMARCAÇÃO e CREATE↔CANCELAMENTO incerto, incluindo duas unidades/calendários e ACK perdido, verificando **zero commits sobrepostos e zero chamadas ao provedor extras**. **Trinity:** conferir hashes, versões, evidências de transação independente, os 12 vetores e adjudicar matriz #47 sem promover gate por PASS offline.

**Estado:** 0/10 gates E2E comprovados; NO-GO operacional. Nenhum banco, migration, workflow, provedor, autenticação real, WhatsApp, merge, deploy ou gasto autorizado por este contrato.
