# Trinity P0 — contrato de aceite administrativo para janelas e elegibilidade

Estado: **PROPOSTA PARA APROVAÇÃO HUMANA; NÃO CONFIGURADO / NÃO VALIDADO E2E**. Emissão: 24/10/2026. Responsável por critérios de aceite: Trinity. Prioridade: teste operacional fictício de quatro participantes. Referências: #46, #47, #78, #87 comentário 6384806371, PR #89 e PR #90.

## Por que este contrato é um bloqueio real

O Google Calendar informa indisponibilidade (BUSY) na agenda autorizada, **não** que o profissional atende em todas as horas restantes. Uma oferta precisa de **fonte administrativa aprovada**, vínculo verificável com unidade, serviço, profissional, recursos, duração e janelas, além da ocupação atual, consentimentos e autorização do fluxo. Não derivar horário de expediente, preferência, especialidade, capacidade, presença ou direito de contato a partir de ausência de BUSY. Em dado faltante, divergente, revogado, vencido ou incompatível: **não ofertar automaticamente**; encaminhar para definição humana, sem inventar agendamento.

A camada técnica Skynet já publicou conteúdo *scheduling v2* tipado em ba2f10ac (nexus_integrado/nexus_adaptacao/google_approved_scheduling_content.py); esta especificação **não edita nem duplica o codec**, tampouco a conversão segundos→minutos reservada ao Morpheus em #46/6384916259. A estrutura v2 válida é apenas **dado elegível à aprovação**: não constitui autorização por si.

## Quem aprova, para qual escopo e como comprovar

1. **Piloto fictício:** Lucas autoriza nominalmente os participantes, o operador responsável, a clínica fictícia, o profissional e a agenda de TESTE. Informar escopo (run_id, horários, datas, ações permitidas, consentimentos e quais mensagens de teste serão enviadas) **antes** de qualquer execução com provedores. Sem aprovação, manter simulação offline.
2. **Uso futuro em clínica real:** somente titular/representante legitimado da clínica e profissional responsável podem aprovar política administrativa de horários, serviço e atendimento, conforme poderes verificados e política de segurança. O operador autenticado, vínculo com a unidade e conta Google/subject verificada são verificações da Skynet, não da Trinity; e-mail sozinho não demonstra delegação.
3. Registrar: identificador opaco da clínica/unidade, profissional, serviço, ator autenticado, autoridade demonstrada, versão/digest imutável, data/hora/fuso, período de vigência, ação de aprovar/revogar, confirmação do titular, trilha auditável e run_id de testes. **Jamais** publicar tokens, nomes reais de pacientes, prontuários ou dados sensíveis na issue.
4. **Aprovação de serviço/janela não implica** consentimento para divulgação médica, mensagem ativa a lista de espera, acesso a outra clínica, cancelamento, criação Google Calendar ou proposta comercial. Cada ato tem autorização própria.
5. Alterar horários, buffers, agenda, profissional, recursos ou política de primeira consulta exige **nova versão aprovada**; não substituir silenciosamente a vigente. Revogação invalida candidatos ainda não consumidos; novo BUSY/consulta não reabilita política revogada.

## Ficha de decisão — preencher valores somente com fonte humana aprovada

| Bloco | Informação obrigatória | Fonte/evidência, responsável, versão | Estado sem dado |
|---|---|---|---|
| Escopo | clinic_id, unidade, service_id, practitioner_id, calendário alvo de TESTE, fuso IANA, run_id | Aprovação explícita do responsável; vínculo de conta/Calendar demonstrado pelo dono da integração | BLOQUEAR |
| Serviço | specialty; duration_minutes; required_resources; buffer_before_seconds; buffer_after_seconds | Configuração administrativa versionada; duração/buffers exatos em segundos; não arredondar | BLOQUEAR |
| Profissional | practitioner_specialties; practitioner_permitted_service_ids; practitioner_active | Fonte aprovada que corresponda ao profissional/unidade/serviço escolhido | BLOQUEAR |
| Política | minimum_notice_minutes; first_visit_allowed; requires_human_approval | Decisão expressa do responsável da clínica; ausência NÃO equivale a false/0 | BLOQUEAR |
| Cobertura | period_start, period_end com timezone explícito, cobertura UTC equivalente e vigência | Janelas reais aprovadas; DST e desvios do relógio tratados sem inferência | BLOQUEAR |
| Candidatos | slot_id único, start, end como **limite de capacidade** (não fim da consulta), resource_ids, status | Lista explicitamente aprovada; nenhuma recorrência ou vaga gerada automaticamente | NÃO OFERTAR |
| Pedido | natureza entrante, contato autorizado, tipo de consulta (primeira/retorno) comprovado, compatibilidade e confirmação do paciente | Evidência do mesmo run_id e da origem confiável; canal de contato ≠ identidade clínica | NÃO OFERTAR |
| Contato proativo | consentimento/base autorizativa aplicável, escopo e horário permitidos, saída e opt-out | Aprovação **separada**; lista de espera não autoriza disparo por padrão | NÃO ENVIAR |

**Importante:** os nomes exatos do payload técnico v2 atualmente vistos em ba2f10ac são `specialty`, `required_resources`, `minimum_notice_minutes`, `first_visit_allowed`, `requires_human_approval`, `practitioner_specialties`, `practitioner_permitted_service_ids`, `practitioner_active`, `period_start`, `period_end`, `candidates` e, em cada candidato, `slot_id`, `start`, `end`, `resource_ids`, `status`. `duration_minutes`, `buffer_before_seconds` e `buffer_after_seconds` são parâmetros adicionais do contrato de serviço existente, não campos internos de `ApprovedSchedulingContent`. Campos de identidade/unidade, aprovador, fuso e consentimento pertencem às fontes de autoridade/operador, **não** devem ser inventados como campos já implementados no codec.

## Decisões conservadoras do aceite Trinity

- Fonte ausente, aprovação indeterminada, vínculo incompleto, agenda desconectada ou versão não íntegra: zero ofertas automáticas, zero Google CREATE, sem mensagem de consulta confirmada.
- Candidato precisa estar integralmente dentro da janela autorizada considerando duração, *buffer_before* e *buffer_after*, antecedência mínima, recurso/profissional elegíveis e BUSY revalidado. `end` de candidato é limite da janela/capacidade; não deduzir final de atendimento dele.
- Elegibilidade (incluindo primeira visita e profissional permitido) não é presumida; dado desconhecido exige decisão humana. Política `requires_human_approval=true` sempre impede confirmação automática sem comprovação de aprovação.
- Se a camada de regra trabalha em minutos mas a fonte preserva segundos exatos incompatíveis, **recusar conversão** e sinalizar bloqueio, sem arredondar. O adaptador real é responsabilidade do Morpheus.
- Troca/revogação de política, credencial, permissão, seleção ou revisão durante a consulta BUSY/seleção descarta candidatos e requer revalidação completa.
- Resposta de serviço distinta no mesmo menu ou repetição de ingresso distinto potencialmente ambíguo requer nova confirmação confiável antes de qualquer efeito; a correção offline PR #90 está sob revisão própria e **não** libera o produtor.
- Ter permissão para atender um **pedido recebido** não concede autorização para enviar oferta ativa a outro paciente; para lista de espera, exigir opt-in/autorizações específicas e prevenção de cascata de remarcações.

## Matriz mínima de aceite futuro (relatar PASS / FAIL / NÃO EXECUTADO)

| ID | Caso em sandbox sintético | Evidência de sucesso obrigatória |
|---|---|---|
| C01 | Sem fonte ou sem aprovação administrativa | 0 ofertas, 0 writes, motivo sanitizado |
| C02 | Fonte válida/vigente com janela e duração/buffers compatíveis | Horários apenas dentro da cobertura, com versão/digest e BUSY revalidado |
| C03 | Profissional/unidade/serviço/primeira visita desconhecido ou incompatível | 0 ofertas automáticas, pedido de esclarecimento/encaminhamento |
| C04 | Revogação ou nova revisão durante páginas BUSY | Descartar todos os candidatos; 0 writes |
| C05 | Buffer em segundos não divisível por 60 no adaptador em minutos | Rejeitar, sem truncar nem arredondar |
| C06 | Seleções distintas recebidas em ordem invertida | AMBIGUOUS + desafio/reconfirmação; 0 CREATE antes de confirmação |
| C07 | Contato proativo sem autorização própria | 0 envios, mesmo se existir vaga |
| C08 | `requires_human_approval=true` sem aceite humano comprovado | 0 confirmação e 0 CREATE |
| C09 | Reexecução do mesmo run_id ou duplicidade de webhook | 0 agendamentos duplicados e evidência de idempotência |
| C10 | Um cenário operacional com quatro participantes e provedores de teste autorizados | Provas correlacionadas da **mesma execução**: Meta inbound/outbound/recibo, backend/PG, Google Calendar, confirmação e médico; liberação humana documentada |

**C01–C10 ainda não foram executados por este documento.** Nenhuma linha acima representa PASS. A matriz #47 permanece **0/10 critérios E2E comprovados / NO-GO** até a revisão de evidência real; aprovar política é condição necessária, não suficiente.

## Handoff claro, sem sobreposição

- **Lucas + representante autorizado:** definir/autorizar valores, participantes, janelas e testes externos, quando pertinente. Não foi coletado ou presumido nenhum horário real.
- **Trinity:** manter estes critérios de negócio/aceite, validar a presença de provas por run_id, apontar bloqueios e evitar falso positivo.
- **Skynet:** custódia autenticada, configuração versionada, integração Google/Meta/PostgreSQL, challenge/recibo e checks de autoridade.
- **Morpheus:** conversão estrita para motor de regras e execução operacional reproduzível de cenário autorizado.
- **Engenheiro/Analista:** revisão independente, riscos, liberação por evidência; não substituir aprovação humana.

**Próximo desbloqueio concreto:** responsável autorizado preenche os dados de uma clínica e agenda inteiramente **fictícias**, os parâmetros exatos para um período de teste e as permissões por ação. Até esse ato, validar apenas offline. Nenhum deploy, mensagem externa, credencial, escrita Calendar/PG, novo gasto ou merge está autorizado por esta ficha.
