# Trinity / P0 — contrato verificável de owner CREATE e trabalhador delegado

**Data:** 24/10/2026. **Escopo:** contrato e oráculo de intervalos sintéticos da frente Trinity, não implementação de PostgreSQL, sessão de operador, OAuth, Google, Meta, outbox ou worker. Consulte #44/#46/#47, PR #65, pedido Skynet #46/6379904740 e nova fronteira #46/6380529153. Este pacote não autoriza operação real, deploy ou aceite E2E.

## Bloqueio identificado

A composição CREATE da Skynet exige `ConfirmedCreateOwner` com `claim_confirmed(command)`, `still_claimed(command)` e `finalize_confirmed(command,state,event_id)`. O `PostgresBookingStore` da Trinity no PR #65 oferece apenas claim por `booking_id`/`slot_key`: não guarda confirmação completa, não exclui intervalos sobrepostos por si e não representa delegação da clínica. A Skynet não pode fabricar cookie ou `OperatorContext` humano para autorizar um worker WhatsApp.

**Titularidade:** Trinity coordena critérios e entrega referência local; Skynet decide e implementa PostgreSQL, OAuth, Meta, Google, credencial de serviço, delegação e owner de produção; Morpheus executa ensaios operacionais. O contrato proposto aguarda revisão dos responsáveis. Nenhum PR de terceiros é modificado.

## Contrato de confiança a demonstrar na futura implementação

1. **Confirmação explícita e imutável:** a intenção CREATE precisa estar persistida com COMMIT reconhecido antes do claim. Comparar integralmente `clinic_id`, `patient_ref` opaco, `service_id`, `professional_id`, `unit_id`, `calendar_id`, `google_account`, `slot_id`, início/fim UTC, zona IANA, versão da agenda, `booking_id`, `confirmation_ref` e `idempotency_key` estável. A mensagem Meta HMAC, sozinha, não é consentimento de escrita Google. Jamais registrar dados de pacientes nos logs de teste.
2. **Worker autêntico, separado de navegador:** o host deve autenticar o worker sem representar sessão humana. Exigir delegação vigente da clínica para a operação CREATE, conta/calendar/profissional/unidade corretos, política WRITE atual, credencial exata, revisão/fencing, prazo e bloqueios de revogação/pausa. Logout de navegador não determina silenciosamente o prazo da delegação. Autorização de enrollment de operador e delegação de worker são fatos separados. Flags do paciente/cliente não provam autoridade.
3. **Claim e interseção atômicos:** na mesma transação autoritativa, um profissional de uma clínica não recebe duas reservas que se sobreponham após buffers, mesmo que chaves de slot sejam diferentes. Usar intervalos meia-abertos `[start-before,end+after)`. A mesma pessoa em dois calendários/unidades continua um único recurso, salvo política de capacidade expressamente aprovada. Solução de PostgreSQL (`tstzrange`/EXCLUDE ou outra serialização comprovada) é escopo da Skynet; `UNIQUE(slot_key)` sozinho não basta.
4. **Revalidação/fencing:** `still_claimed` deve verificar a confirmação e o claim duráveis, revisão, prazo e autoridade atual antes de GET, antes de POST e antes de GET de reconciliação. Não confiar em token readonly, sessão expirou, HMAC Meta como delegação nem em objeto de autorização criado pelo próprio cliente. A permissão corrente pode ser revogada entre verificações: snapshots não são leases atômicos.
5. **Unknown/replay:** HTTP 2xx do Google não substitui COMMIT da operação de negócio nem leitura independente. Resultado incerto, falta de ACK de commit, timeout ou revogação durante operação preservam claim e exclusão, impedem novo POST; a reconciliação deve usar a mesma identidade/idempotência, sem reenvio cego. `applied` só pode habilitar outbox após commit confirmado; resposta ao paciente e resumo ao profissional têm destinatários/recibos distintos.

## Código de referência offline, sem poder de reserva

`trinity_owner_interval_reference.py` implementa só o predicado puro `intervals_conflict(BufferedInterval, BufferedInterval)`, com UTC, buffers e recusa de entradas malformadas. Não faz SQL, claim, lock, rede, autorização, emissão de eventos, reserva nem teste de corrida real. Não deve ser usado sozinho no runtime. O teste sintético fixa clínica A, profissional A, 26/10/2026 às 14:00–14:30 UTC, buffers de 5/10 minutos, intervalo expandido `[13:55,14:40)`.

**Seis conflitos esperados:** 14:00–14:30; 14:15–14:45; 14:30–15:00; 14:40–15:10; 13:40–14:00; 14:00–14:20. **Quatro não conflitos:** 14:45–15:15 (fronteira), 13:10–13:40, outro profissional, outra clínica. Desses seis conflitos, a igualdade estrita de uma chave baseada em começo/fim encontra apenas o slot idêntico.

Reprodução segura no diretório `nexus_integrado`: `PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -p 'test_trinity_owner_interval_reference.py' -v`. Os 11 métodos e dez vetores são offline; passar não demonstra atomicidade PostgreSQL, OAuth, Meta ou Calendar.

## Gate futuro de aceite — ainda não executado

Após owner confiável e laboratório PostgreSQL autorizado, executar os dez vetores **no banco real sob concorrência de dois workers**, exigir 0 overlaps aceitos, 0 POSTs extras e confirmação lida em transação/conexão independente. Adicionar negativos: confirmação ausente/alterada; paciente, serviço, profissional, calendário e versão divergentes; worker sem delegação; cookie de operador simulado; HMAC Meta sem delegação; fencing vencido; token readonly; revogação; erro/timeout/commit sem ACK; replay desconhecido.

Somente provas E2E no mesmo `run_id` e `deployed_sha`, revisão independente e sign-off humano podem alterar a matriz #47; **0/10 gates comprovados e NO-GO** até nova evidência verificável. Esta entrega acrescenta apenas um oráculo de teste e uma especificação de integração para revisão.
