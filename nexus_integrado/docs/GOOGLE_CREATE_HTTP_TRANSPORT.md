# Transporte HTTP CREATE — desativado, sem integração ao runtime

Skynet, 24/10/2026. Base local `66d69fd` da composição Google. Apenas este
contrato, `nexus_adaptacao/google_calendar_write_transport.py` e
`tests/test_google_calendar_write_transport.py` são novos. Não modifica writer,
coordenador, journal/outbox, OAuth, remarcação/cancelamento ou infraestrutura.

Inspeção anterior: transportes existentes `google_readonly._http_get_json`,
`google_integration_runtime.fetch_google_certificates` e
`nexus_agenda_google.GoogleCalendarSomenteLeitura` são de leitura/OAuth, não
satisfazem o contrato de escrita PR64. Não foram ampliados ou substituídos.
Busca GitHub e branches Calendar não localizaram outro transporte de escrita.

## Contrato limitado

`GoogleCalendarCreateTransport(allowed_calendar_id=..., enabled=False)` é um
callable compatível com **HttpRequest original do PR64**. Gate off por padrão;
calendário exato vem da configuração confiável do host, nunca de JSON público.
Não é verificador de autorização/consentimento: apenas transporta o bearer já
validado na composição. Não lê token de ambiente nem renova credencial.

- Host HTTPS fixo `www.googleapis.com`, sem porta/userinfo/fragmento ou proxy.
- GET somente do ID hexadecimal estável de evento; POST somente na coleção
  exata com `sendUpdates=none`. URL canônica, calendário exato e sem codificação
  dupla/travessia de caminho. Recusa aliases e calendário contendo `/`, `\`, `%`.
- Cabeçalhos exatos Authorization/Accept e Content-Type no POST. Sem cookies,
  Host injetado, headers extras ou controle CR/LF.
- POST aceita exclusivamente o formato fictício do candidato: título fixo,
  status confirmed, transparência opaque, instantes UTC, ID e fingerprints.
  Sem paciente, descrição, convidados ou notificações. PATCH/DELETE recusados.
- `HTTPSConnection` recebe host fixo, verificação de certificado/hostname por
  `SSLContext(PROTOCOL_TLS_CLIENT)` e certificados padrão do sistema. Sem contexto
  inseguro/customizado. Não usa `create_default_context` para evitar seu efeito
  ambiental `SSLKEYLOGFILE`; não ativa logging de chaves TLS.
- Uma chamada de request por invocação, conexão fechada ao terminar. Nenhum
  redirect, retry, refresh, reenvio após timeout ou fallback de endpoint.
- Timeout de socket no máximo cinco segundos (ou o limite menor solicitado pelo
  candidato); orçamento monotônico verificado entre fases/chunks. Corpo de
  resposta limitado a 256 KiB, JSON UTF-8 objeto, sem duplicatas/NaN/compressão.
- 3xx/timeout/corpo inválido => `HttpResponse(0)`, resultado ambíguo; não significa
  que POST não foi aplicado. Candidato existente pode reconciliar via GET, não
  há POST automático novo. HTTP 4xx/5xx preserva status sem ler/expor corpo de erro
  (inclusive GET 404), deixando a classificação ao writer existente.

**Limite importante:** timeout de socket não garante prazo total de DNS do
sistema operacional, cabeçalhos ou framing/trailers chunked recebidos lentamente
(inclusive dentro de read1). O host precisa de
um deadline externo que realmente interrompa execução antes de prometer limite
wall-clock. O orçamento entre chunks não elimina essa limitação da biblioteca.
Não usar thread abandonada como garantia de que uma mutação não aconteceu.

Transporte não autentica operador, concede escrita, reclama intent ou confirma
paciente. Deve permanecer sob composição de confirmação exata e resultado
persistido. O `CalendarWriteCandidate` ainda não está incorporado nesta base;
import ausente falha fechado. Nenhuma configuração de host foi alterada.

## Proveniência e testes offline

Fixture isolada usa, sem copiar para a branch:
PR64 `cac935d0d0701df92a80cfabe05c5df7bfe79fa2`, arquivo
`nexus_integrado/nexus_adaptacao/calendar_write_candidate.py`, Git blob
`b8aada1366ac8c8455ebba80a1aad531a7d770cc`. Os bytes são verificados antes de
importar; a fixture é a mesma descrita em GOOGLE_CREATE_BOOKING_COMPOSITION.md.

```sh
cd nexus_integrado
NEXUS_CREATE_DEPENDENCY_FIXTURE=/caminho/fixture PYTHONPATH=. python -m unittest \
  tests.test_google_calendar_write_transport -v
python -m py_compile nexus_adaptacao/google_calendar_write_transport.py \
  tests/test_google_calendar_write_transport.py
```

22 testes PASS, zero falhas/erros/skips com fixture; compilação PASS. Socket real
bloqueado; HTTPSConnection substituído por fake em todos os testes de transporte.
Um teste compõe o writer PR64 verdadeiro: GET 404 → POST → resposta aplicada
validada. Outros cobrem TLS, origem/calendário/shape/headers, redirects, timeouts,
limite de bytes, JSON inválido, status 4xx/5xx e ausência de retries. Sem fixture,
20 testes de transporte SKIP explicitamente e dois testes de gate continuam.

Nenhum HTTP real, Google, banco, deploy, merge, instalação ou custo. Suíte global
não executada. Código local não é aprovação de acesso/provedor/E2E.

Fontes oficiais consultadas: [http.client](https://docs.python.org/3/library/http.client.html)
e [ssl](https://docs.python.org/3/library/ssl.html). As garantias efetivas do
módulo são limitadas acima, não inferidas do simples sucesso dos mocks.
