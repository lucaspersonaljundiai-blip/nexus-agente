# CREATE: deadline supervisionado após spawn, sem ativação

Skynet, 24/10/2026. Base local `a5d4b7e285b21ca95b4c5023a67af2eb79c615cf`.
Cinco arquivos novos: wrapper, helper fixo, testes, child sintético fixo e este
contrato. Não modifica writer, composição de criação, OAuth, journal, Morpheus,
transporte HTTP existente ou runtime. Não há instalação, dependência nova ou
execução de rede nesta entrega.

## Garantia precisa, sem prometer hardwall absoluto

`GoogleCalendarProcessTransport` adiciona supervisão **depois que Popen retorna**.
Diferentemente de apenas timeout de socket, o processo-pai pode terminar o filho
preso em DNS, cabeçalhos ou framing/trailers HTTP. Expiração, saída parcial,
inválida, grande demais ou erro do processo resultam em desconhecido (`status=0`),
sem retry. Mesmo resposta válida seguida de hang é desconhecida. O filho deve
terminar com código zero e fornecer resposta válida dentro do orçamento.

**Não é uma garantia incondicional de tempo total.** Criação do processo,
agendamento do sistema operacional e latência de kill/reap estão fora de um
limite absoluto; wait de cleanup pode aguardar sem limite se o SO não concluir
a terminação. Kill e wait são obrigatórios: não há thread abandonada, processo
intencionalmente destacado ou alegação de que timeout significa POST não aplicado.
Uma falha de cleanup não devolve sucesso; produz erro fixo que o candidato trata
como desconhecido. Não houve verificação no Render/gthread.

## Contrato de segurança e integração futura

- `enabled=False` e `host_process_execution_accepted=False` por padrão. Ambos
  precisam ser explicitamente verdadeiros. A segunda flag não é prova de aceite:
  o host deve verificar capacidade, controle de concorrência/recursos, encerramento
  e isolamento reais antes de a configurar. Nenhuma flag foi ligada no runtime.
- Calendário exato obrigatório; reaproveita a validação GET/POST do transporte
  existente. Remarcação/cancelamento continuam fora desta frente.
- `Popen` recebe somente intérprete absoluto, `-I -S -B` e helper absoluto fixo.
  Sem shell, comandos genéricos, PATH/PYTHONPATH, sitecustomize, import do pacote
  aplicativo, init/WSGI ou `preexec_fn`. `close_fds=True` fecha descritores do host,
  inclusive marcados como herdáveis. Não se promete uso exclusivo de posix_spawn:
  o caminho padrão C fork/exec do subprocess sem callback Python é aceito.
- Ambiente explícito só contém LANG/LC_ALL. Tokens ficam apenas em stdin privado,
  nunca argv/ambiente/logs; stdout privado contém somente resposta JSON limitada;
  stderr aponta para DEVNULL. Sem arquivo temporário com credenciais.
- Entrada máxima 32 KiB; saída máxima 256 KiB. Pipes não bloqueantes e selector
  usam prazo monotônico (configuração entre 0,05 e 10 s, default 5 s, também limitada
  pelo request). Nenhum retorno aplicado é aceito após a validação ultrapassar
  o deadline. Não se usa communicate com captura de saída ilimitada.
- Helper é fixo e SHA-256 conferido antes do spawn. O diretório de código precisa
  ser confiável/imutável no deploy: verificação de hash não substitui proteção do
  filesystem contra substituição concorrente. Intérprete absoluto e biblioteca
  padrão também são fontes confiáveis do host, não sandbox contra código local
  comprometido. Não há caminho de helper configurável.
- Helper carrega bytes verificados de somente dois módulos, por caminho fixo,
  dentro de pacote sintético sem executar `nexus_adaptacao/__init__.py`. Não importa
  aplicativo/servidor. Compila os próprios bytes conferidos, sem segunda leitura.
- Resultado continua evidência de transporte. Intent confirmado, autorização de
  escrita, claim durável, reconciliação e commit do coordenador seguem necessários.
  Interromper o filho não desfaz POST eventualmente aceito pelo Google.

## Fonte exata do helper e suas dependências

Helper `_google_calendar_create_worker.py` SHA-256:
`eb453ad0f17a92c2ce9e0e74308824d814498dcb05833d47eecc0d6086b12dd9`.
O wrapper confere esse valor; atualização exige revisão conjunta.

Dependências explícitas do helper:

- Writer PR64 `cac935d0d0701df92a80cfabe05c5df7bfe79fa2`, Git blob
  `b8aada1366ac8c8455ebba80a1aad531a7d770cc`. Continua ausente da base, não foi
  incorporado por esta entrega. Dependência ausente/divergente => desconhecido.
- Transporte CREATE existente SHA-256
  `629484f80f64b274e42a9f56fcdac3f86270bb7543baeed449722b49c99114be`.

## Testes executados — nenhum helper de rede lançado

Os testes substituem SOMENTE por monkeypatch o caminho/hash do helper pelo child
fixo `tests/fixtures/calendar_process_synthetic_worker.py`, SHA-256
`e2652cd1debafe23beef111306577752fe30528aa8067e5a8ad18ae8d6b2283a`.
Esse child não importa networking nem aplicativo. O spy de Popen recusa qualquer
outro caminho: o helper que poderia chamar Google **nunca é lançado nos testes**.
O helper real tem fonte/hash/compilação conferidos, não teste de execução HTTP.

```sh
cd nexus_integrado
NEXUS_CREATE_DEPENDENCY_FIXTURE=/caminho/fixture PYTHONPATH=. python -m unittest \
  tests.test_google_calendar_process_transport -v
```

16 testes focados PASS; zero falhas/erros/skips com fixture PR64 byte-pinada.
Processos sintéticos reais provam hang/partial/valid-then-hang kill+reap, limite de
saída, JSON/exit inválido, falha de spawn, gates/hash, startup isolado, ambiente
limpo, ausência de FD herdável e descarte de stderr. Teste de duração é smoke
local, não SLA de latência do SO. Sem fixture, 14 testes de processo SKIP explícitos
e dois testes de configuração/hash continuam; isso não equivale a aprovação.

Aceite do host permanece pendente. Nenhum serviço Render, evento Google, banco,
credencial, runtime, deploy ou custo foi alterado. Próximo passo autorizado futuro:
validar capacidades/limites do host com child inofensivo antes de considerar
qualquer ativação; não ativar por sucesso destes testes locais.

Fonte: [subprocess Python 3.12](https://docs.python.org/3.12/library/subprocess.html),
que documenta a ressalva de latência da criação de processo e o isolamento de FDs.

Revisão de cleanup: falha em selector.close não pode pular kill/reap. Finally
aninhado preserva a limpeza e um teste com child inofensivo real verifica que
falha de fechamento nunca retorna sucesso e não deixa filho sem reap.
