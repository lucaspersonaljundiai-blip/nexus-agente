# CREATE Google — composição local, desativada, não implantada

24/10/2026. Skynet. Somente três arquivos novos: adaptador, testes e este contrato.
Nenhuma mudança em writer, coordenador, OAuth, PostgreSQL, journal/outbox,
remarcação/cancelamento Morpheus, infraestrutura ou configuração de runtime.
Não há endpoint novo, consentimento emitido, credencial criada ou ativação.

## Proveniência exata e dependências separadas

Base local `7b09fa96c43f2c6b867d6d7bd9190184d056ad3f`, tree
`978434a8f4047d5b822bd6b425263a042fdc8a37`, equivalente à tree do candidato
remoto Skynet `a758dcb6176b652d89dba72868f47db25eeb4eec` informado pelo coordenador.
Issues #44/#46 e fontes atuais dos PRs #64/#65 consultadas antes de editar.
PR #86 Morpheus continua responsável por cascade/workflow; seu código não foi
incorporado. Nenhum merge automático de branch de equipe foi feito.

Dependências originais usadas **somente em fixture isolada**, fora desta tree:

| Fonte imutável | Arquivo | Git blob SHA-1 |
|---|---|---|
| PR64 `cac935d0d0701df92a80cfabe05c5df7bfe79fa2` | `nexus_integrado/nexus_adaptacao/calendar_write_candidate.py` | `b8aada1366ac8c8455ebba80a1aad531a7d770cc` |
| PR65 `ed1396edf5c4d421d163b4da83f135f1fffdc305` | `nexus_integrado/trinity_booking_boundary.py` | `eaa056a8a783054c0c28dff7c3aa74172137e6a7` |
| PR65 `ed1396edf5c4d421d163b4da83f135f1fffdc305` | `nexus_integrado/trinity_calendar_adapter.py` | `d60db8dfb813031a307eb95651ff029b6759affe` |

O adaptador importa essas dependências somente após gate explícito. Se ausentes,
recusa antes de reclamar a intenção ou chamar o provedor. A incorporação futura
exige decisão/revisão do coordenador; esta entrega NÃO copia nem inclui módulos
dos PRs na branch. Os testes verificam bytes contra os blobs acima, não confiam
em nome de arquivo, branch móvel ou implementação substituta.

## Fluxo e autoridade

1. `enabled=False` por padrão. O host fornece sessão real, disponibilidade
   existente, verificador de escrita separado, owner durável, relógio e transporte.
2. `ConfirmedCreate` é envelope congelado de intenção `WriteIntent` original,
   operador, sujeito Google, paciente opaco, serviço, slot, zona IANA, versão de
   agenda, referência de confirmação e chave estável. Construí-lo **não confirma**
   paciente ou concede autoridade. O owner deve comparar TODOS os campos com a
   confirmação explícita durável, reclamar atomicamente intenção/idempotência e
   manter exclusão do intervalo com buffers. Mudança, replay, unknown ou claim
   concorrente devem ser recusados. O mesmo booking_id determina o event_id do
   writer original; o adaptador não gera IDs de evento ou retries novos.
3. `CurrentCreateAuthorization` é apenas resultado do verificador confiável do
   host, NÃO prova autossuficiente de consentimento. Ele deve verificar credencial
   de escrita, conta/sujeito, clínica/agenda/profissional/unidade, consentimento
   humano explícito e política atual. Nenhum caminho converte readonly em escrita.
   Referências de credencial/consentimento/política devem identificar evidência
   real persistida. Não aceitar JSON/flags do cliente como essa evidência.
4. O coordenador Trinity chama o adaptador de claim exato do owner, depois o
   `CandidateWriterAdapter` original. Após o GET inicial do writer, seu
   `prewrite_check` confere claim, autorização atual e consulta NOVA da
   `GoogleOperatorAvailability`, incluindo buffers existentes. Compara paciente,
   serviço, zona, versão, slot/profissional/unidade/início/fim. Depois revalida
   configuração, autorização (inclusive rotação do token) e claim; disponibilidade
   não pode envelhecer mais de cinco segundos durante as verificações finais.
   No relógio final, confere validade de política/configuração/credencial/sessão
   e reaplica available_options para não atravessar a antecedência mínima.
5. Somente o coordenador retorna resultado depois de `finalize_confirmed`.
   `applied` do provedor não é commit PG. Falha no commit retorna `unknown`.
   Unknown mantém claim/exclusão e exige reconciliação do owner, sem novo POST.
   Esta composição não implementa worker de recuperação ou comunicação ao paciente.

A classe usa deliberadamente os loaders privados `_policy`/`_schedule` da versão
pinada da disponibilidade para conferir paciente/serviço/zona antes e depois da
consulta, porque o DTO público de opções não contém esses dados. Não duplica as
regras nem amplia aquele DTO. Exige o MESMO resolver de sessão na composição.
Isso é um vínculo de compatibilidade local explícito, a rever se essa interface
mudar. Usa `_validate` do writer pinado antes de claim para rejeitar intenções
malformadas sem I/O; não substitui sua validação na tentativa.

## Bloqueios reais, sem autoridade fictícia

- **Owner durável de confirmação exata ainda necessário.** PR65
  `PostgresBookingStore.claim(booking_id, slot_key)` não armazena/compara a
  intenção completa, consentimento ou intervalo com buffers. Não satisfaz
  `ConfirmedCreateOwner`; passá-lo diretamente é rejeitado. Não foi criado outro
  journal concorrente ao Morpheus.
- **Verificador/credencial de escrita real separado ainda necessário.** OAuth e
  cofre readonly atuais permanecem readonly. Nenhum grant real foi solicitado.
- **Transporte autenticado e limites de I/O do host ainda necessários.** O
  transporte injetado deve cumprir TLS/origem fixa/timeouts e não repetir mutações.
- **As dependências de PR64/65 não estão nesta base.** Import ausente falha
  fechado; fixture de teste não é incorporação nem autoridade de implantação.
- **Disponibilidade Google + create NÃO são transação atômica.** Claim local
  protege apenas concorrentes que respeitam o mesmo owner. Um escritor externo
  ainda pode inserir evento entre leitura e POST; exige controle operacional e
  reconciliação, nunca promessa de ausência absoluta de conflito.
- A escrita continua restrita ao evento fictício do candidato original; não é
  autorização para usar agenda/paciente real. Não houve Google, PG, WhatsApp,
  alteração de credenciais, merge, deploy, instalação, CI ou custo nesta rodada.

## Reprodução e resultado

Materialize os três arquivos originais, nos commits exatos acima, em diretório
isolado com caminhos relativos `trinity_booking_boundary.py`,
`trinity_calendar_adapter.py`, `nexus_adaptacao/calendar_write_candidate.py`.
Isso é entrada de teste, não parte da entrega nem instalação automática.

```sh
cd nexus_integrado
NEXUS_CREATE_DEPENDENCY_FIXTURE=/caminho/fixture PYTHONPATH=. python -m unittest \
  tests.test_google_create_booking tests.test_google_operator_availability \
  tests.test_google_operator_calendar_reader -v
python -m py_compile nexus_adaptacao/google_create_booking.py tests/test_google_create_booking.py
```

**41 testes PASS**: 26 novos + 15 regressões de disponibilidade/leitura; zero
falhas/erros/skips com fixture pinada. Sockets bloqueados nos novos testes de
integração; owner/provedor são doubles em memória, sem durabilidade ou prova de
concorrência distribuída. Inclui sucesso, replay, buffers, claim/intent alterado,
readonly/expiração/revogação, rotação de token, versão/paciente/zona divergentes,
resposta perdida, unknown, conflito, falha de finalização e dependência ausente.
Sem fixture, os 25 testes de composição explicitamente SKIP; apenas o teste de
gate roda. Isso não deve ser apresentado como integração aprovada. Suíte global
não executada nesta rodada.

Revisão independente reproduziu expiração de configuração e travessia da
antecedência mínima durante a última verificação de claim, ainda dentro de cinco
segundos. Corrigidas com rechecagem final e regressões (incluindo política).
