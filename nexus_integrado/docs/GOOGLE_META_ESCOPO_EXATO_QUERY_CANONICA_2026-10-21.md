# NEXUS — Escopo exato Google por profissional/unidade e query Meta canônica

**Data:** 21/10/2026. Candidato offline PR #25, revisão humana obrigatória.

## Problema 1: calendário permitido ≠ profissional/unidade autorizados

Antes, `ClinicGoogleReadGrant` permitia calendários por ID, mas `read_scoped_google_busy` aceitava qualquer `CalendarScope` cujo ID constasse da lista. Mesmo sendo um adapter local sem OAuth real, isso permitiria a configuração errada ou entrada adulterada associar o calendário do profissional A à unidade/profissional B. Uma agenda ocupada poderia não bloquear o profissional esperado.

### Contrato endurecido

- A credencial efêmera **atestada pelo backend** agora exige `calendar_scopes`: uma tupla explícita de `CalendarScope(calendar_id, professional_id, unit_id)`, em correspondência **exata** com `calendar_ids`.
- Rejeita vínculo vazio, calendário autorizado não associado, calendário não autorizado no mapa, ID duplicado e associação duplicada de (profissional, unidade) a agendas distintas.
- O leitor valida **a tripla exata** de origem antes de passar bearer token ao leitor Google; troca de profissional ou unidade falha antes do transporte, mesmo com calendário permitido.
- A atualização modifica intencionalmente o contrato: chamadas que criavam `ClinicGoogleReadGrant` sem `calendar_scopes` devem adicionar o mapeamento certificado pela clínica. **Não preencher automaticamente com valores vindos de consulta HTTP ou WhatsApp.**
- Continuam obrigatórios consentimento e papel atestados no servidor, pausa, whitelist, vencimento, escopo exclusivo `calendar.events.readonly`, janela temporal curta. São **atestações locais, não OAuth validado no NEXUS**.

`tests/test_google_calendar_scope_binding.py`: 14 novos testes; a fixture anterior de `test_google_clinic_reader.py` foi adaptada. Falhas de leitura não podem ser interpretadas como vagas livres.

## Problema 2: GET Meta com decodificação permissiva

A biblioteca padrão `parse_qsl` pode aceitar escapes percentuais inválidos ou ignorar campos vazios extras. Isso criaria interpretações divergentes entre servidor, proxy e handler de webhook em certas entradas malformadas.

### Contrato endurecido

- `verify_meta_subscription_query` pré-valida consulta bruta **antes** de `parse_qsl`: exatamente três parâmetros, nomes literais `hub.mode`, `hub.verify_token`, `hub.challenge`, nenhum duplicado ou extra, escape `%xx` obrigatório válido, sem fragmento `#` ou controle.
- Valores continuam permitindo codificação `%xx` legítima; modo, token e desafio continuam verificados independentemente.
- Não altera o webhook POST, não publica servidor HTTPS, não conecta app/conta Meta e não envia mensagens.
- `tests/test_meta_handshake_query_canonical.py`: 13 testes de aceitação canônica e rejeição de escapes, chaves codificadas, separadores extras, fragmentos e segredo errado.

## Problema 3: evento Google com mesmo ID e horários divergentes durante paginação

O leitor `fetch_google_busy_snapshot` já paginava completamente e mantinha bloqueios por hash de ID e horário. Contudo, o mesmo ID de evento com **início diferente** produzia hashes distintos, sendo interpretado como dois eventos independentes, sem detectar que o fornecedor poderia ter alterado a agenda durante a leitura.

- Agora `source_events_by_id` conserva a identidade original do evento durante toda a leitura; se o mesmo ID reaparece com intervalo diferente, a leitura falha **fechada** (nenhum snapshot confiável retornado).
- A reaparição exatamente idêntica permanece idempotente e é deduplicada. Eventos distintos continuam bloqueando independentemente.
- `tests/test_google_pagination_event_identity.py` acrescenta 7 verificações com transportes falsos de mudança de início/fim, repetição íntegra, IDs diferentes e erro sem dados privados.
- **Limite:** isso detecta contradições observáveis, não transforma a paginação Google em leitura atômica nem evita alterações invisíveis entre páginas. Continua proibido tratar bloqueios lidos como autorização de agendamento.

## Aplicação às seis frentes

1. **Segurança:** identidades de agenda exatas e callback sem parsing ambíguo; credenciais preservadas fora do repositório.
2. **Agendamento:** um busy de profissional não é relabelado como de outro; falha não cria horário livre.
3. **Integrações:** contratos de leitura GET Google e handshake GET Meta ficam mais restritos; nenhuma ligação de produção é declarada.
4. **Cobrança:** mensagens de teste, chamadas de leitura, opções e desafios de verificação não criam paciente cobrável. Modelo por clínica + **pacientes únicos efetivamente atendidos**; custo de mensagens é interno.
5. **Captação:** utilizar apenas dados fictícios e declarações de simulação, sem prometer integração em produção.
6. **Experiência:** enquetes e confirmação explícita continuam exigidas; briefing médico/profissional contém somente motivo, primeira consulta/retorno e exames/quais, com histórico e observações separados.

## Gatilhos ainda pendentes antes de produção

OAuth real do NEXUS por clínica, contas empresariais Meta/WhatsApp e webhook HTTPS, verificação de ambiente, associação verificada de profissional por gestor, autenticação multi-tenant de ponta a ponta, armazenamento de segredos, escrita idempotente Google, consentimento LGPD, banco com backups, monitoramento e piloto autorizado.

**Isolamento:** branch de rascunho; sem merge em `main`, sem deploy Render, sem paciente ou clínica reais, sem faturamento, sem alterar o projeto NÁUTILOS.

Resultado de CI: consultar a última execução GitHub Actions do próprio commit PR #25, não inferir sucesso somente por registro de código.
