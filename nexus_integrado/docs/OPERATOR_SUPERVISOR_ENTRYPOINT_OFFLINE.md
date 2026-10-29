# Entrada supervisionada — revisão offline, desligada por padrão

Nada neste incremento publica, migra, concede acesso, cria credenciais, usa SQL
real ou altera o comando Render existente. Testes com provedores falsos não
comprovam PostgreSQL real nem autorização de produção.

## Caminho mínimo, após autorização externa

A entrada proposta é `nexus_adaptacao.operator_supervisor_wsgi:application`.
A importação só constrói objetos; não abre conexão, busca certificados ou cria
threads. O hook precisa inicializar **um worker, duas threads, sem preload**.
Exemplo para revisão de uma futura implantação autorizada (não executado):

```sh
gunicorn --config nexus_integrado/gunicorn_meta_lab_conf.py \
  --chdir nexus_integrado nexus_adaptacao.operator_supervisor_wsgi:application \
  --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 30
```

São necessários `NEXUS_OPERATOR_SUPERVISOR_ENABLED=1`,
`NEXUS_OPERATOR_SUPERVISOR_SERVICE_ID` já aprovado e, opcionalmente,
`NEXUS_OPERATOR_SUPERVISOR_CAPACITY` (1–1000; padrão 32), além da configuração
OAuth existente. O DSN **obrigatório e único** é
`NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN`, com usuário `nexus_pilot_runtime_v1`;
não há fallback para Meta/admin. O conector SCRAM existente verifica a conexão;
o nome do usuário no URI, isoladamente, não demonstra privilégios seguros.

No navegador, o operador usa `/operator/login` e depois abre
`/operator/pilot/supervisor`. A página autenticada oferece **Iniciar/Parar**,
obtém CSRF da sessão e faz POST de mesma origem. Não solicita copiar token,
não aceita sessão por variável de ambiente e não inicia automaticamente.
Login/OAuth normal permanece disponível; esta entrada não publica cerimônias
de enrollment/WRITE com conexões independentes. O fluxo de aprovação continua
separado. Todos os botões falham fechados se faltar sessão ou autoridade.

## Limites e custódia

- Reader, sessão, política WRITE, vault, scope e owner usam os mesmos objetos
  connect/cipher/index da composição OAuth concreta.
- O builder lê o scope protegido, configuração aprovada e políticas atuais;
  nada é inferido da existência de um cookie, consentimento ou nome de serviço.
- Mudança de qualquer configuração `NEXUS_*` bloqueia os callbacks de conexão,
  READ e WRITE antigos. O próximo request encerra a montagem antes de remontar;
  o watch da sessão também perde acesso e aposenta o host. Um novo START ainda
  exige autenticação e todas as verificações. Não há promessa de interromper
  uma requisição HTTP já enviada ou apagar fisicamente memória.
- Rotas START/STOP preservam origem HTTPS, cookie e CSRF; HTML tem no-store,
  CSP restrita e não inclui credenciais de Google. O CSRF fica só na página da
  própria sessão; os logs de acesso existentes não registram query/cookie.
- Schemas, ACLs mínimos não-owner, revisão de políticas, configuração/scope
  cifrados, credenciais READ/WRITE válidas e callbacks OAuth aprovados precisam
  existir por autorização externa. Este código não os provisiona. A falta de
  qualquer um resulta em erro sanitizado, nunca em concessão implícita.
- Sessão expirou, foi revogada, worker terminou ou configuração mudou: o host
  perde a capacidade de novos efeitos. A fila não é um daemon de produção nem
  autorização permanente; a janela é curta e vinculada ao operador.

A implantação real, ACLs e validação de PostgreSQL/provider continuam pendentes.

`GET /healthz` é apenas liveness local: 200 sem I/O/configuração/sessão, com
`production_ready=false`; outros métodos retornam 405. Webhook GET/POST continua
503 antes de START autorizado; o handshake Meta não contorna a supervisão.
