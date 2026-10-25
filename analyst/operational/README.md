# Executor local isolado: entrada explícita e persistência

Base: PR129 `3c8cc98ee06dfd56244765f725c31c927b4be574`. Runtime bounded,
sem daemon, rede, modelo, shell recebido, serviço ou credencial. Não é ligação
aos chats/rotinas existentes nem executor produtivo. O perfil permanece inativo;
a CLI autoriza explicitamente uma tarefa sintética local por invocação.

## Usar

Na raiz do repo, com Python 3.10+ (execução verificada em 3.12.14):

```sh
python -B -m analyst.operational.runtime init --db ./local-runtime.sqlite
python - <<'PY'
import json, time
from pathlib import Path
now = int(time.time())
Path('command.json').write_text(json.dumps({
    'message_id': 'request-1', 'correlation_id': 'conversation-1',
    'sender_id': 'analyst-operational', 'recipient_id': 'skynet-local-worker',
    'task': {'task_id': 'synthetic:request-1', 'activity': 'review_evidence',
             'instruction_version': '1.0.0'},
    'valid_from': now, 'valid_until': now + 120}))
PY
python -B -m analyst.operational.runtime submit --db ./local-runtime.sqlite --command ./command.json
python -B -m analyst.operational.runtime status --db ./local-runtime.sqlite --message-id request-1
```

`init` exige arquivo inexistente, cria com modo 0600 e nunca apaga/substitui banco.
Falha de inicialização também preserva o arquivo para inspeção. `submit` e `status`
exigem banco existente com versão e definição exata de tabelas/índices/triggers;
não migram esquema desconhecido. Não versionar banco, command.json ou journals.
Diretório e arquivos pertencem ao operador local confiável; não usar diretório
compartilhado/adulterável. Não há proteção contra outro processo com o mesmo UID.

`submit` aceita até 8192 bytes de JSON, rejeita chaves duplicadas e campo extra,
usa IDs/correlação fornecidos e permite somente a política compilada
`synthetic:<message_id>` + `review_evidence` + versão `1.0.0`. A tarefa somente
calcula o digest de uma fixture fictícia imutável. Nenhum texto/código/handler da
entrada é executado. Autoridade não vem de `sender_id`: o host inicia o processo
Analista e associa seu pipe ao papel esperado. O worker separado é iniciado só
após commit da admissão e running; ele também revalida o tempo antes do efeito.
IDs do JSON são comparados com a política do host, não autenticação externa.

## Persistência e retorno

Adaptador SQLite local direto das interfaces LINK: usa Lease, WorkerEvent,
apply_event, apply_terminal e read_terminal_receipt sem importar módulos de teste
ou traduzir SQL PostgreSQL. Estado é persistido entre invocações. Binding canônico
completo e claim inicial são atômicos; eventos usam IDs derivados de message_id,
não correlation_id. Resultado adicional e recibo terminal são gravados na mesma
transação. Replay válido só relê; mesmo ID com conteúdo divergente é rejeitado.
Novos IDs correspondem a novas tarefas sintéticas autorizadas pela política.

Host faz leitura no contexto local do executor e autoriza entrega ao pipe Analista.
O processo Analista confirma o digest recebido; esse ACK é salvo separadamente.
`consumed_by` permanece NULL: SELF-ACK não foi reinterpretado como ACK cruzado.
`status` usa autorização do usuário local que abriu a CLI, não identidade enviada
em JSON, e permite ler resultado histórico mesmo após expiração do comando.
Reenvio por `submit` requer validade atual. Não existe revogação dinâmica/ACL por
usuário neste backend; adicionar usuários remotos exige outra fronteira autenticada.

Qualquer binding sem terminal fica `reconciliation_required`: não concede segunda
execução, nem mesmo se houver crash antes do handler. Falha após efeito e antes do
commit não recupera o resultado perdido. Não há lease recovery automático, retry
cego ou promessa de exatamente uma execução. Após erro de I/O/commit, consultar
`status` antes de qualquer decisão. Não editar estado para forçar execução.

Os processos compartilham host/usuário, não são sandbox. Timeout de pipe é 10s;
filhos são encerrados ao fim/falha. SQLite usa transações serializadas locais,
sem provar comportamento PostgreSQL/produção ou resistência a queda de energia.
Não há upgrade de esquema nesta versão. Backups, reparo e migração exigem decisão
separada; banco incompatível é rejeitado e preservado.

## Verificação focal

```sh
python -B -m unittest analyst.operational.test_runtime -v
```

Cinco testes: CLI/processos/readback após encerramento/replay; conflito e
identidade/atividade inválida; falha injetada após worker real retornar e antes do
terminal (reconciliação sem reinvocação); esquema incompatível/reinit preservam
bytes; readback rejeita resultado/vínculo terminal inconsistentes. Não são prova de integração dos chats nem autenticação externa.


## Entrada durável e consumo explícito (#128)

Incremento empilhado na PR131 `81b07e68459974432c01274cc7b8bbc1d8ee5cf2`.
Sem alterar schema, criar outra fila ou substituir Store por PgLedger. As mesmas
linhas `command_binding` / `link_tasks` agora admitem `pending`: conteúdo já
persistido, mas **sem admissão de execução**, sem evento e sem worker iniciado.
`Lease`/eventos LINK só são usados após transição para `claimed`.

```sh
python -B -m analyst.operational.runtime enqueue --db ./local-runtime.sqlite --command ./command.json
# O processo terminou; o comando continua persistido como pending.
python -B -m analyst.operational.runtime consume --db ./local-runtime.sqlite --message-id request-1
python -B -m analyst.operational.runtime status --db ./local-runtime.sqlite --message-id request-1
```

Não executar o `submit` imediato antes deste exemplo para o mesmo ID. Para um
comando já concluído, enqueue/consume não executam novamente. `submit` permanece
compatível para comandos novos; para um binding pending já existente ele apenas
retorna pending, exigindo consume explícito.

Símbolos de encaixe em `runtime.py`:

- `enqueue(store, body)`: valida entrada do processo Analista pela política local
  do host, vincula conteúdo canônico/ID e tarefa atomicamente, não executa.
- `consume(store, message_id, *, verified_executor_id)`: exige principal worker
  fornecido pelo host, busca payload persistido, revalida política/tempo e reclama
  um pending sob a mesma transação serializada. A transição exige geração 1,
  identidade/validade esperadas, last_timestamp=0 e ausência de eventos anteriores.
- `read_return(store, message_id, *, verified_recipient_id)`: exige principal
  Analista do host e reutiliza readback validado. Autoriza leitura histórica
  separadamente da identidade histórica do executor, sem alterar SELF-ACK.

A CLI não aceita esses principais em opções ou JSON: associa os papéis pela
invocação local e pipes que controla. Isso não autentica usuários remotos. O host
continua permitindo somente a política sintética fixa; uma fronteira remota não
pode copiar esses parâmetros do envelope. `status` interno é leitura de baixo
nível, não endpoint de autorização externa.

Distinção conservadora: pending válido pode ser consumido; pending vencido retorna
pending_expired sem claim. Uma interrupção antes do commit da transição deixa
pending; depois do commit deixa claimed. Qualquer claimed/running admitido sem
terminal continua reconciliation_required, mesmo após lease vencido. Não há
retorno para ready/pending, tentativa nova automática ou chamada a RECOVER_SQL
da PR108. Reenvio reencontra o mesmo binding e não cria execução. Em conclusão,
terminal+resultado continuam atômicos e ACK do Analista separado, como na PR131.
Nenhum outbox externo foi criado. Não há garantia de exactly-once, chats conectados,
PostgreSQL ou operação contínua.

Na PR132, o schema físico da PR131 permanecia igual. O incremento de transporte
abaixo exige esquema v2, sem migração automática. Código antigo trata pending sem terminal como reconciliação e não o
executa. Não usar ferramentas externas para resetar estado/lease; isso quebraria
a prova de ausência de execução. A autoridade de um comando pendente é reavaliada
no consumo; policy/relógio não são concedidos pelo conteúdo persistido.

Teste focal novo (4 casos, sem repetir a suíte DTO):

```sh
python -B -m unittest analyst.operational.test_entry.EntryTests -v
```

Cobre enqueue/encerramento/consumo/retorno/replay, conflito e principais inválidos,
pending expirado, interrupção após claim e após efeito antes do terminal seguida
de lease expirado (zero redispatch). A suíte original de runtime é regressão
relevante porque submit/status/CLI foram modificados; não é nova prova remota.

## Ponte GitHub desativada por padrão — composição offline

Base deste incremento: PR132 `7cd0b7075171421066b44171668b8d7d6525161b`.
`github_bridge.run_once` compõe HTTP injetado com enqueue, consume e read_return
reais, inclusive processos separados e SQLite persistente. Não conecta chats.
PR108 github_adapter descobre issues; não oferece admissão de comentários ou
retorno autenticado, portanto não foi usado como identidade nem executor.

O host fornece Store, Policy(repository, issue_number, issuer,
publication_actor_id, verifier), transport, source_comment_id, authorization e
signature; deve passar enabled=True explicitamente. Ausência de política falha
fechada. O corpo do comentário é somente o JSON estrito de AnalystCommand já
documentado, nunca Markdown, shell ou instrução livre. Autor GitHub compartilhado
não distingue agentes e não concede autoridade. A política sintética permanece fixa.

A autorização chega separadamente pelo host: objeto com exatamente version=1,
repository, issue_number, source_comment_id, issuer, sender_id, recipient_id,
command_sha256, valid_from e valid_until (segundos Unix inteiros). O hash vincula
runtime.canonical(asdict(command)); Ed25519 verifica os bytes do prefixo
`b'nexus-command-authorization-v1\x00'` seguidos de runtime.canonical(authorization)
em UTF-8. O host fixa a chave pública e o emissor. Não há assinador no runtime.
Validade/escopo são revalidados antes de consumo e publicação. Política, relógio,
verificador e transporte são fronteiras confiáveis do host; não aceitar esses
objetos do comentário. O worker continua revalidando sua política local.

O esquema **v2 é incompatível com bancos v1**: rejeita e preserva arquivos antigos,
sem migrar/apagar. Inicializar arquivo novo explicitamente. external_delivery no
mesmo SQLite vincula fonte, ID e digest antes do consumo e registra a tentativa
de publicação antes do POST. Não substitui command_binding/link_tasks nem cria
outra fila de execução. Uma corrida de fontes divergentes pode deixar um comando
pending não consumido; o vínculo transacional impede que a ponte o execute.
Esse pendente exige inspeção, não drenagem automática. Um futuro consumidor de
fila precisará incluir o vínculo da fonte na admissão atômica.

Uma tentativa persistida nunca autoriza novo POST, mesmo se a conexão falhou antes
do envio. reconcile(..., enabled=True) somente lê recibos externos e confirma
corpo/ator/ID estável atuais. Ausência, ambiguidade ou listagem incompleta mantém
publication_uncertain e exige decisão humana. internal_analyst_ack é confirmação
local separada de publication_confirmed; esta apenas prova existência do comentário,
não leitura por outro agente. SELF-ACK não muda. Não há exatamente uma execução,
entrega garantida ou recuperação de efeito sem terminal: reconciliation_required
continua bloqueando reinvocação.

GitHubHTTP é opcional, não ativado pela CLI: recebe callback do host para cabeçalho
de autorização, não busca env/segredos. Usa API fixa, sem redirects/proxy ambiente,
timeout de 5s por requisição, resposta máxima de 64KiB, corpo do comando de 8KiB,
sem retries. Reconciliação examina no máximo duas páginas de 100 comentários e
relê o ID encontrado. Timeout por socket não garante prazo total de rede; transporte
injetado deve respeitar os limites. Não há polling/serviço permanente.

Verificação reproduzível, sem sockets nem credenciais reais:

```sh
python -B -m unittest analyst.operational.test_github_bridge -v
python -B -m unittest analyst.operational.test_runtime.RuntimeTests.test_incompatible_schema_and_reinit_preserve_existing_file -v
```

Seis testes novos: default off; composição assinada/replay/conflito de fonte;
assinatura/binding/tempo inválidos; timeout após POST reconciliado sem repost;
timeout antes de POST e limite de corpo; efeito sem terminal bloqueia execução e
publicação. Mais uma regressão focal de preservação de esquema/arquivo. Fixtures
usam o vetor público RFC8032, nunca chave de implantação. cryptography 50.0.0 já
estava instalado; nenhum pacote foi baixado. A biblioteca é requisito explícito
do verificador Ed25519 e dos testes; não há fallback sem assinatura.

Ativação externa ainda depende de identificar emissor real e chave pública fixada,
canal independente para autorização assinada, transporte GitHub autenticado e
aprovação operacional do host/banco. Nada disso foi configurado ou testado online.
Processos continuam sob o mesmo usuário local confiável; SQLite não prova PostgreSQL.

## Entrypoint finito da ponte (sobre PR135)

Base: `f82748085cf00735b61726fbb551326b3f3332a5`. O módulo github_cli compõe
GitHubHTTP real, Ed25519Verifier, Store existente e run_once/reconcile. Continua
desativado por padrão; não instala serviço, não faz polling e não assina comandos.

```sh
python -B -m analyst.operational.github_cli run-once
python -B -m analyst.operational.github_cli reconcile
# Ambos retornam {"status": "disabled"}, sem abrir banco/pipe/rede.
```

O arquivo público de política do host exige exatamente repository, issue_number,
issuer, publication_actor_id (ID numérico da conta técnica GitHub) e public_key_hex
(chave pública Ed25519 em 64 caracteres hexadecimais minúsculos). Fica no diretório
confiável do host, fora do comentário; não confiar em configuração enviada por
remetente remoto. Não contém token nem chave privada. O host fixa os valores antes
da execução; argumentos públicos não substituem controle de acesso do host.

Preparação offline, com política pública e comando já escolhidos pelo host:

```sh
python -B -m analyst.operational.github_cli prepare --policy policy.json --command command.json --comment-id 123
```

Retorna authorization e signing_bytes_base64: exatamente domínio e JSON canônico
que um emissor independente poderia aprovar e assinar. Não concede autoridade,
não gera chaves, não verifica uma assinatura nem promete que o comando será aceito.
Não solicita configuração de signer ao usuário nesta etapa. Uma futura assinatura
viria de um ambiente confiável do emissor; a chave privada não pertence ao executor.

Invocação **futura**, somente depois de autorizar destino/conta/envio e fornecer
autorização destacada válida; os exemplos abaixo não foram executados contra rede:

```sh
python -B -m analyst.operational.github_cli run-once --enable --policy policy.json --db local-runtime.sqlite --comment-id 123 --authorization authorization.json --signature-hex signature.hex --auth-fd 3
python -B -m analyst.operational.github_cli reconcile --enable --policy policy.json --db local-runtime.sqlite --comment-id 123 --auth-fd 3
```

O descritor 3 é apenas exemplo: um processo host confiável deve criar os.pipe(),
passar somente a ponta de leitura com subprocess pass_fds, escrever o cabeçalho
`Bearer ...` sem newline e fechar a ponta de escrita. A origem da autenticação
não está implementada/configurada: o host recebe uma capacidade efêmera autorizada;
não procuramos token no ambiente, arquivo ou CLI. Não usar redirecionamento de
arquivo, argumento de shell ou fixture pública como credencial real. Pipe exige
EOF em até 5s, máximo 4096 bytes, rejeita arquivo regular e CR/LF, fecha após leitura
e desabilita herança. Não há garantia de apagar cópias em memória ou isolamento
contra o mesmo UID/host. A CLI encerra após uma operação.

Antes de consumir, GET /user deve corresponder exatamente a publication_actor_id.
A mesma conferência ocorre imediatamente antes de POST, restrito à issue fixada.
Conta técnica não autentica agente/chat. Em falha antes do POST mas depois de
persistir a tentativa, o resultado permanece incerto e não autoriza repetir envio.
Reconcile também exige preflight e somente lê a publicação; pode atualizar o recibo
local. Retorna confirmação de existência externa, não ACK de outro agente.

Falhas retornam JSON sanitizado bridge_request_failed com código de saída 1, sem
traceback, caminhos, corpo remoto ou credenciais. Esse erro **não prova ausência de
efeito**: consultar estado local e reconciliar; nunca apagar banco/reiniciar binding
para forçar execução. Estados disabled/publication_uncertain também são resultados
JSON explícitos; código 0 sozinho não significa entrega confirmada. O banco precisa
existir e ter esquema v2; a CLI da ponte não inicializa nem migra arquivos.

Teste focal offline reproduzível:

```sh
python -B -m unittest analyst.operational.test_github_cli -v
```

Seis testes PASS: default-off/erros sanitizados; bytes canônicos sem assinador;
CLI→cliente HTTP real com opener simulado→runtime/processos→retorno/replay;
conta divergente sem consumo; timeout depois do POST e reconciliação sem repost;
pipe rejeita arquivo/injeção de cabeçalho/excesso e fecha descritor. Somente fixture
pública em memória; zero sockets reais. Revisão estática independente sem bloqueio
essencial. Não repetimos suítes anteriores sem mudança nos respectivos componentes.

Ponto de ativação restante: identificar e aprovar emissor/chave pública e autorização
assinada independente, conta GitHub e destino exatos, e autorizar um envio sintético
limitado com capacidade HTTP efêmera fornecida pelo host. Nenhuma dessas capacidades
foi criada/acessada. Não há prova de rede autenticada, conexão aos chats ou autonomia.

## Rota administrada opcional (offline, sobre PR136)

Base `d2d03d564e33ddef2125c7101cce1deec7d20844`. GitHubHTTP aceita somente
`managed_proxy=True/False`; o host pode escolher a rota fixa do ambiente
`http://proxy:8080`, sem usuário/senha. Não aceita URL de proxy do comentário,
argumento livre ou variável de ambiente. Na CLI, `--managed-proxy` seleciona essa
rota, mas **não substitui --enable**. Sem opt-in, ProxyHandler({}) continua direto.
Não há fallback entre rotas, retries ou mudança de configuração de rede.

A seleção explícita ignora NO_PROXY para não cair silenciosamente na rota direta.
O proxy transporta HTTPS para api.github.com por CONNECT; a validação TLS/hostname
usa ssl.create_default_context() e o bundle de CA já configurado pelo host. Não
instalamos certificados nem desligamos validação. GitHubHTTP rejeita outros hosts,
HTTP simples, userinfo e fragmentos antes de obter o cabeçalho de autenticação.
Redirects continuam proibidos; limites de tempo/corpo permanecem iguais.

O proxy administrado e sua CA integram a fronteira de confiança: interceptação TLS
administrada pode observar o cabeçalho. Não prometer segredo visível somente ao
GitHub. A autorização para GET autenticado por essa rota está **pendente**; esta
entrega apenas implementa o encaixe offline. Nenhuma rede real de transporte,
credencial, proxy ambiente ou certificado foi alterado/exercitado nestes testes.

```sh
python -B -m unittest analyst.operational.test_managed_route analyst.operational.test_github_cli.CLITests.test_cli_real_http_client_runtime_and_readonly_reconcile -v
```

Três testes novos de rota/limites e uma regressão de composição da CLI: opt-in
não habilita execução, rota fixa e túnel HTTPS, CA/hostname validados, redirects
off, destino inválido antes de autenticação, timeout sem fallback e erro sanitizado.
Todas as aberturas são simuladas; nenhum teste comprova conectividade pelo proxy.

## Preflight finito exclusivo de identidade (sem ativação Render)

Base PR137 `4019c9b6daae5d26bead902ca4939cc16ef5b0d1`. O helper
`identity_preflight.run_once(enabled=False, authorization_header=None,
expected_login=None, expected_id=None, managed_proxy=False)` reutiliza GitHubHTTP:
único GET fixo https://api.github.com/user, TLS/hostname/CA existentes, redirects
bloqueados, timeout 5s e resposta máxima 8192 bytes. Não executa a ponte/tarefa,
não publica comentário e não consulta credenciais no ambiente ou disco.

Host confiável fornece explicitamente política de login/ID e callback de capacidade
efêmera, somente após autorizar aquela invocação. Sem enabled=True, não toca o
callback nem rede. Retorna verified somente com HTTP200 e login/ID exatos; saída
contém somente status, HTTPstatus, comparação e identidade esperada quando válida.
Outros campos do perfil, identidade divergente, corpo/headers/erros e capacidade
nunca são retornados. unverified não distingue por si só DNS/TLS/política/token;
HTTP401 só é informado quando observado. Sem retry/fallback. Rota administrada
segue opt-in do host e exige autorização própria; não contorna egress negado.

```sh
python -B -m analyst.operational.identity_preflight
# {"status": "disabled"}; sem flag para ativar pelo módulo.
python -B -m unittest analyst.operational.test_identity_preflight -v
```

Quatro testes novos offline: default-off/política inválida sem acesso à capacidade;
GET fixo com comparação dupla e descarte dos demais dados; divergência/tipos/chaves
duplicadas/corpo excessivo/header inválido rejeitados; HTTP401/erro de transporte
sanitizados sem retry. Fixtures públicas somente; nenhum ensaio externo.

**Execução futura no serviço Free permanece bloqueada.** Sem Shell/SSH/job avulso,
o servidor atual não oferece invocação finita aprovada. Este helper não cria
endpoint público, hook de startup/restart, serviço, marcador local ou credencial.
Reinícios/spindown não são autorização nem garantem exactly-once; chamadas repetidas
ao helper fazem novas consultas, exigindo controle externo do host. Não usar este
módulo como start command esperando executar preflight autenticado.

Antes de executar será necessário definir mecanismo seguro de invocação explícita
no ambiente escolhido e autorizar uso de capacidade existente adequada, sem exigir
credencial nova por presunção. Nenhuma presença/valor de credencial foi consultada
nesta entrega. Diagnóstico operacional e ambiente permanecem sob coordenação do
executor responsável; não houve alteração na branch de diagnóstico nem deploy.
HTTPS anônimo comprovado em outro runtime não autentica conta, chats ou canal.

## Invocação administrativa assinada — proposta offline

Sobre PR142 `392466330bd3fbb90b484609c147fab81a57880a`, IdentityAdmin é uma aplicação
WSGI sem servidor/startup: GET /health apenas responde ok; POST administrativo
/admin/github-identity-read exige assinatura e só pode disparar GET /user externo.
Não há POST ao GitHub, tarefa, outbox, banco ou publicação automática de resultado.
Não montar/ativar no serviço existente sem alinhamento e aprovação per-action.

Host constrói uma única instância por processo com enabled=True, Trust(audience,
account_login, account_id, public_key), callback authorization_header e
capability_kind='github_user'. Qualquer configuração incompleta/tipo incompatível
fica disabled. A categoria é declaração confiável do host, não detecção por token:
GET /user é preflight de capacidade de usuário (PAT/user access), não verificador
universal de installation token. Não há troca automática de endpoint; 401/403 não
significam automaticamente credencial inválida, nem /user comprova acesso ao repo.

Entrada administrativa exige Content-Type application/json, Content-Length até4096,
sem query/transfer encoding, JSON sem duplicatas e exatamente authorization e
signature_hex. Authorization contém exatamente operation='github_identity_read',
audience, account_login, account_id, authorization_id, issued_at, expires_at.
Campos de identidade/escopo devem coincidir com host; ID não vazio limitado,
tempos inteiros Unix, issued<=now<expires e 0<TTL<=60s. Assinatura Ed25519 independente
sobre b'nexus-identity-read-v1\\0' (byte NUL final) + JSON canônico UTF-8 do objeto
authorization. Chave pública é do host, nunca do visitante. Não se aceita token,
proxy, URL ou operação arbitrária do payload. Reutiliza Ed25519Verifier e preflight.

Assinatura e validade são verificadas em toda chamada, inclusive replay; tempo
revalidado após aquisição do lock. A consulta só inicia dentro da validade; sua
conclusão pode ocorrer depois. Uma operação por instância; chamadas simultâneas
recebem busy. Teto padrão de3 tentativas autenticadas por vida da instância,
configurável pelo host entre1 e10; falhas também consomem tentativa. Até expires,
mesmo authorization_id/conteúdo relê cache, divergência retorna conflito. Falhas
ficam em cache e não são repetidas automaticamente. Não há logs da autorização,
secretos ou perfil; respostas JSON sanitizadas usam Cache-Control:no-store.

Reinício perde cache/teto e pode repetir SOMENTE GET durante a validade, consumindo
quota. Múltiplos processos/instâncias multiplicam limites; não é rate limit global
nem exactly-once. Não estender essa regra a comandos mutantes/POST/outbox. Host deve
impor timeout de leitura do corpo no servidor e não registrar corpo/assinatura/
cabeçalhos; esta aplicação não fornece servidor nem defesa global contra tráfego.

```sh
python -B -m unittest analyst.operational.test_identity_admin -v
```

Quatro testes offline: desligado/health/assinatura/escopo/tempo/categoria/parsing
inválidos antes do cliente; GET fixo/resposta sanitizada/cache/conflito/teto;
concorrência1/revalidação temporal; falha sem retry e repetição possível após restart.
Fixtures RFC8032 públicas, nenhuma credencial real. Ativação depende de aprovar
montagem protegida, autoridade independente/chave pública, tipo/capacidade de usuário
do host e deploy separado. Nenhuma dessas ações foi executada nesta entrega.

### Servidor mínimo executável, sem deploy aplicado

Start Command exato para health seguro + rota administrativa **desligada**:

```sh
python -B -m analyst.operational.identity_server
```

Usa PORT do host (padrão8000), bind0.0.0.0, uma instância IdentityAdmin e servidor
síncrono de um worker, backlog1. Não serve arquivos. GET /health retorna ok;
rota administrativa fica503 sem confiança/capacidade completas. Nenhum preflight
é executado ao iniciar/reiniciar. Listener HTTP exige terminação HTTPS confiável
na futura montagem; não expor autorização assinada em HTTP público.

Antes da WSGI, cabeçalhos+corpo têm prazo absoluto de2s (também interrompe envio
gota a gota), corpo<=4096 e buffer completo. Content-Length duplicado, Transfer-
Encoding, Expect e tamanhos inválidos são rejeitados antes da aplicação. Timeout
pode simplesmente fechar conexão; cliente não deve presumir execução. Socket de
resposta também tem timeout. O servidor não registra requests, headers, corpos ou
tracebacks. Limites locais não garantem disponibilidade/rate limit global.

Contrato futuro do host: --enable --host-policy /caminho/publico.json --auth-fd N.
Arquivo público estrito: audience, account_login, account_id, public_key_hex,
capability_kind='github_user'. Instância valida configuração antes de consumir o
pipe privado herdado do host; reutiliza read_auth_pipe existente. Callback retém
capacidade somente em memória. Nada procura token no env/disco nem recebe token
do visitante. Configuração ausente/inválida ou pipe falho inicia health seguro e
rota fechada. PORT é a única variável lida pelo entrypoint. Não fornecemos fonte
de credencial nem configuramos o serviço; um launcher confiável ainda precisa
prover pipe se/quando aprovado. Não usar token em argv/arquivo/log.

```sh
python -B -m unittest analyst.operational.test_identity_server -v
```

Quatro testes novos em loopback apenas: health/default-off/sem arquivos; limites
HTTP antes da app; corpo interrompido/timeout e recuperação; cabeçalhos incompletos
com deadline e um worker. Primeiro ensaio revelou entrada na app após EOF causado
pelo timer; corrigido com conferência do prazo antes da WSGI, quatro testes PASS.
Revisão independente sem bloqueio essencial. Não repetimos testes externos nem
suítes sem impacto. Nenhuma montagem, deploy, credencial real ou custo realizado.

### Launcher de Secret File designado — contrato futuro, não provisionamento

identity_launcher fecha a ligação arquivo→pipe→servidor existente. Apenas --enable
permite ler o caminho absoluto explícito --secret-file; não descobre arquivos nem
consulta GH_TOKEN. Política pública é validada primeiro. Arquivo deve ser regular,
sem symlink final, <=4096 bytes, contendo `Bearer <capacidade>` e opcionalmente um
único LF final. CR/LF interno, arquivo ausente/excessivo e política incompatível
falham fechados antes de iniciar servidor/rede. Diretórios/arquivo são do host
confiável; confirmar compatibilidade do arquivo materializado antes de ativar,
sem relaxar silenciosamente a rejeição de symlink.

Launcher escreve no pipe anônimo, fecha a escrita, herda somente a leitura para
identity_server e fecha sua cópia. Valor não vai em argv, env, logs ou arquivo
adicional. Filho recebe somente PORT e PYTHONDONTWRITEBYTECODE; não copia env do pai,
incluindo proxies/configurações de CA. Usa CA padrão do sistema; isso precisa ser
adequado ao host escolhido. Stdout/stderr do filho descartados, erro do launcher
é JSON fixo. Capacidade fica em memória até encerramento, sem promessa de zeragem.
Sem --enable inicia o servidor fechado e não lê arquivo algum de capacidade.

Build candidato, **não executado aqui**, na raiz (manifesto existente declara
cryptography==50.0.2; contém também dependências da aplicação existente):

```sh
python -m pip install -r nexus_integrado/requirements-hosted-demo.txt
```

Start futuro após autorização específica e provisionamento pelo operador:

```sh
python -B -m analyst.operational.identity_launcher --enable --host-policy /etc/secrets/identity-policy.json --secret-file /etc/secrets/github-user-capability
```

Nomes acima são designações propostas, não arquivos existentes. Campos públicos
da política: audience, account_login, account_id, public_key_hex, capability_kind
(github_user). O outro arquivo contém capacidade de usuário autorizada; não token
de instalação por presunção. Chave privada do assinador fica FORA do runtime.
Não incluímos signer, geração de chaves ou credenciais: autoridade independente
ainda precisa produzir a assinatura do contrato existente de TTL<=60s.

Morpheus poderá montar no recurso já aprovado somente após confirmar autorização,
SHA/configuração e custo/franquia do build. Preparar build/start/política antes de
salvar Secret Files: save pode disparar deploy; conferir resultado antes de outro
trigger. Aquecer /health antes de assinar o TTL. Enviar uma solicitação assinada;
teto técnico continua3 por processo, não1. Timeout/resultado incerto exige parar.
Essas são instruções futuras, nenhum deploy ou acesso real foi realizado.

```sh
python -B -m unittest analyst.operational.test_identity_launcher -v
```

Quatro testes de fixtures falsas: pipe/EOF/FD/env mínimo sem segredo em argv; formato,
tamanho/symlink/política inválidos sem spawn e erro redigido; default-off sem leitura
e fechamento após falha de spawn; supervisão SIGTERM/falha de wait com término,
espera limitada e kill/reap. Revisão encontrou risco de filho órfão, corrigido antes
da publicação. Nenhuma suíte anterior repetida nesta rodada.
