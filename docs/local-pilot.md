# Teste operacional local do NEXUS

Este roteiro prepara o servidor integrado para um teste acompanhado no computador do operador. Não instala componentes automaticamente, não migra o banco e não comprova que o piloto já funciona. O destino é Linux ou WSL no Windows; `local_server.py` é apenas demonstração e não deve ser exposto na internet.

## Escopo e custos

- Reutilizar o código, PostgreSQL e integrações já existentes. O fluxo guiado atual não precisa de uma API de IA paga.
- Manter os serviços pagos do Render suspensos. Exportar o banco remoto, se necessário, é uma etapa separada: não reativar recursos pagos implicitamente.
- Usar dados de teste. Backup adicional foi adiado pelo operador; isso não autoriza apagar a origem nem trocar chaves de dados existentes.
- Google Calendar e WhatsApp são integrações externas. Antes de habilitar envio real, conferir conta/número, franquias e categoria das mensagens. Se houver despesa necessária, explicar e obter autorização específica.
- O computador precisa ficar ligado durante o teste. Eletricidade e internet existentes continuam sendo utilizadas.

## 1. Identificar o computador

No PowerShell, executar `scripts/local-pilot-diagnostic.ps1` ou consultar Windows, RAM e `wsl --list --verbose` manualmente. O script não instala nada e não pede privilégios administrativos. A ausência de WSL é um resultado do diagnóstico, não uma instrução para instalar sem verificar o ambiente.

## 2. Preparar Linux/WSL e PostgreSQL local

Usar Python 3.12 em ambiente virtual e as dependências fixadas em `nexus_integrado/requirements-hosted-demo.txt`. O driver precisa de libpq 16 ou superior para a autenticação SCRAM exigida pelo runtime. O servidor PostgreSQL também precisa ser 16 ou superior: a delegação consulta `system_user`, disponível a partir dessa versão. A verificação sem rede não consulta a versão do servidor nem suas permissões.

PostgreSQL deve ouvir somente em loopback, com TLS e autenticação SCRAM. A DSN deve incluir explicitamente `sslmode=require&require_auth=scram-sha-256`; a omissão de `require_auth` é rejeitada pelo preflight. A DSN de execução usa o papel restrito `nexus_pilot_runtime_v1`; ela não pode usar o administrador nem o aprovador. Criar/restaurar schema, papéis e permissões é uma operação administrativa separada, nunca feita pelo inicializador abaixo.

Se reutilizar dados existentes, preservar as chaves de criptografia e indexação correspondentes. Criar chaves novas não recupera tokens criptografados com as anteriores. Se a origem suspensa não estiver acessível sem cobrança, manter esse bloqueio explícito e preparar o banco de teste local separadamente.

## 3. Configuração privada e verificação sem rede

Guardar um objeto JSON plano de nomes `NEXUS_*` e valores string fora do checkout, no sistema de arquivos Linux, pertencente ao usuário e com permissão `0600`. Não usar um arquivo `.env` executável, symlinks ou uma pasta compartilhada do Windows que não preserve as permissões. Não enviar credenciais no chat ou no GitHub.

O perfil mínimo de verificação de vida pode conter apenas:

```json
{"NEXUS_OPERATOR_SUPERVISOR_ENABLED": "0"}
```

Com o ambiente virtual ativo, na raiz do checkout:

```bash
python scripts/run_local_pilot.py --config "$HOME/.config/nexus/pilot.json" --check
```

O comando padrão também é `--check`: não abre conexões, não acessa o banco e não inicia processos. Ele mostra nomes dos requisitos ausentes, nunca seus valores. Um resultado `ok` comprova somente a configuração e as dependências locais verificáveis, não a conectividade nem as permissões do banco.

Para o piloto integrado, preencher as configurações exigidas pelo runtime existente. Os perfis `NEXUS_GOOGLE_READ_REFRESH_ENABLED` e `NEXUS_OPERATOR_PILOT_REFRESH_ENABLED` são mutuamente exclusivos. A leitura contínua da agenda não habilita escrita. Cancelamento e remarcação exigem o perfil finito `two-hour-v1`, um novo identificador de execução e as permissões/políticas correspondentes; não reutilizar uma execução encerrada.

Neste lançador, `NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED=1` exige supervisor e OAuth habilitados. Cada item de `NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON` deve corresponder a um vínculo de `NEXUS_GOOGLE_BINDINGS_JSON` (operador, clínica, calendário e conta Google) e incluir `professional_id`, `unit_id` e uma `enrollment_reference` única. A política de escrita e o consentimento Google são verificados separadamente pelo runtime.

Se necessário para o Meta, `NEXUS_META_POSTGRES_DSN` deve coincidir com a DSN local restrita de execução. A presença das duas configurações não comprova schema ou grants. As credenciais administrativas e de aprovação são rejeitadas pelo processo servidor.

## 4. Iniciar o host protegido

```bash
python scripts/run_local_pilot.py --config "$HOME/.config/nexus/pilot.json" --run
```

O comando inicia o WSGI `nexus_adaptacao.operator_supervisor_wsgi:application`, com um worker, duas threads e os hooks existentes, em `127.0.0.1:8765`. Variáveis herdadas de configuração do Gunicorn, Python, PostgreSQL e NEXUS não são repassadas. Somente a configuração privada validada e uma lista mínima de variáveis do sistema entram no processo.

```bash
curl --fail http://127.0.0.1:8765/healthz
```

`{"alive": true, "production_ready": false}` significa somente que o host respondeu. Não é aprovação de implantação nem prova de Google, PostgreSQL ou WhatsApp. O inicializador não executa o comando autenticado START do supervisor.

### Google com HTTPS restrito ao PC

Selecionar explicitamente `--localhost-tls` no `--check` e no `--run`, com `NEXUS_GOOGLE_ORIGIN=https://localhost`. Ao lado do JSON privado, fornecer `localhost-cert.pem` (certificado e cadeia PEM, modo `0600` ou `0644`) e `localhost-key.pem` (chave PEM correspondente sem senha, modo `0600`). O lançador verifica propriedade, arquivos regulares sem links, validade do certificado folha, nome DNS exato `localhost` no SAN e correspondência da chave. O navegador deve verificar a cadeia até sua autoridade de confiança para o piloto.

O Gunicorn recebe TLS diretamente em `127.0.0.1:8765`, com a interpretação de cabeçalhos de proxy desabilitada. Para o navegador abrir `https://localhost` na porta padrão, o PC deve fornecer encaminhamento **TCP em loopback** da porta 443 até essa porta TLS. O processo de encaminhamento deve apenas copiar bytes. Verificar em ambas as extremidades que o bind é exclusivamente loopback. O lançador não configura esse encaminhamento nem instala certificados.

No cliente web Google destinado ao piloto, os retornos exatos usados pelo login, leitura e escrita são `https://localhost/operator/login/callback`, `https://localhost/oauth/google/callback` e `https://localhost/operator/calendar/write/callback`. A identificação supervisionada tem seu próprio retorno `https://localhost/operator/identify/callback` em um host de bootstrap separado. O consentimento continua exigindo identidade, sessão e políticas. A Meta requer uma rota externa própria para webhooks reais.

## 5. Conectar as integrações

Após validar o ambiente local, configurar uma rota pública HTTPS de desenvolvimento apontando para `127.0.0.1:8765`. Validar os limites gratuitos antes de escolher o provedor. Manter o banco privado; não expor `local_server.py`. O proxy confiável do Gunicorn está limitado a `127.0.0.1`, nunca `*`.

Registrar a origem HTTPS exata e os callbacks correspondentes no Google e no Meta. Uma URL de túnel que muda exige atualizar esses cadastros. Validar OAuth, consentimentos, schema, grants e estado da execução antes de tentar START. Falha `supervisor_not_started` não se resolve repetindo START sem identificar o pré-requisito.

## 6. Critérios do teste operacional

Executar com participantes habilitados e consentimento, após liberação do teste real:

| Etapa | Evidência necessária |
|---|---|
| Receber uma mensagem | Assinatura Meta validada e entrada única no banco |
| Consultar horários | Resposta real do Google e disponibilidade revalidada |
| Agendar e confirmar | Reserva persistida, um evento na agenda e confirmação entregue |
| Repetir a mensagem | Nenhuma reserva, evento ou confirmação duplicada |
| Remarcar | Novo horário validado, estado anterior consistente e confirmação entregue |
| Cancelar | Banco e agenda consistentes, confirmação entregue |
| Avisar o profissional | Entrega comprovada ao destinatário autorizado; resumo gerado sozinho não basta |
| Encerrar | Supervisor parado e registro dos resultados sem segredos |

HTTP 200 do envio Meta não comprova entrega ao participante: verificar o recibo. Se alguma etapa depender de código ainda não conectado, registrar como pendente. O envio de resumo ao profissional precisa dessa comprovação específica; não considerar o roteiro completo apenas porque o resumo foi produzido internamente.

## Primeiro cadastro local do operador

O cadastro inicia em `https://localhost/operator/enroll`. Para conferir sua configuração, use `scripts/run_local_pilot.py --config /caminho/privado/cadastro.json --localhost-tls --first-enrollment --check`. Com o certificado confiável e a porta local preparada, substitua `--check` por `--run` para servir a cerimônia. O arquivo deve ter modo 0600 e conter exclusivamente:

- `NEXUS_GOOGLE_ENROLLMENT_ENABLED=1` e `NEXUS_GOOGLE_ORIGIN=https://localhost`
- `NEXUS_GOOGLE_CLIENT_ID` e `NEXUS_GOOGLE_CLIENT_SECRET` do cliente web autorizado
- `NEXUS_GOOGLE_ENCRYPTION_KEY_B64` e `NEXUS_GOOGLE_INDEX_KEY_B64` sob a custódia existente
- `NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN` do papel restrito local, com TLS e SCRAM

A página gera o pareamento do navegador. A identificação seguinte requer as tabelas de login e identificação, acesso PostgreSQL restrito e autorização privada desse pareamento. O supervisor humano usa `google_operator_ceremony_admin authorize`, a pessoa se identifica com Google, o supervisor usa `review` para verificar o `sub` e `approve` para vincular a identidade, operador, clínica e calendário exatos. A pessoa conclui o login pareado no mesmo navegador. Preserve os valores de revisão no terminal privado.

Só depois configure esses quatro valores em `NEXUS_GOOGLE_BINDINGS_JSON` no perfil operacional, selecione o serviço aprovado e obtenha os consentimentos e políticas de Agenda exigidos para cada operação. Mantenha o primeiro cadastro e o supervisor em processos separados. No ensaio de laboratório, use exclusivamente o banco descartável.

### Consentimento de Agenda após o cadastro

Para preparar apenas a ligação da Agenda, confira o perfil com `scripts/run_local_pilot.py --localhost-tls --calendar-consent --config /caminho/privado/agenda.json --check`. Use `--run` somente na transição planejada, após encerrar o processo de cadastro que ocupa a mesma porta. O perfil reutiliza o cliente Google, a origem `https://localhost`, as duas chaves estáveis e a conexão restrita com o mesmo banco e cluster que guardaram o cadastro. Exige `NEXUS_GOOGLE_OAUTH_ENABLED=1` e exatamente um vínculo aprovado em `NEXUS_GOOGLE_BINDINGS_JSON`. Preserve a sessão do navegador. O login normal só é necessário se a sessão tiver expirado.

Abra `https://localhost/operator/calendar/read` para solicitar o consentimento de leitura. Esse perfil não consulta eventos. Para oferecer também `https://localhost/operator/calendar/write`, inclua `NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED=1` e uma inscrição correspondente em `NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON`. Antes de solicitar o consentimento Google de escrita, confirme a política administrativa desse operador, clínica, calendário, profissional e unidade, a referência de credencial prevista, o consentimento da clínica e a validade da política. Durante a inscrição, a autorização para criar eventos deve estar desligada. O perfil não publica rotas de reserva, supervisor, Meta, aprovação administrativa ou cadastro inicial.

A verificação `--check` valida a configuração local. A autorização efetiva da sessão e das políticas depende dos registros existentes no banco. Os seeds de `scripts/local_db/synthetic_calendar_authority.py` usam identidades fictícias em bancos descartáveis e não conferem autorização a pessoas reais.

## Validação desta mudança

Os testes de `test_local_pilot_preflight.py` e `test_run_local_pilot.py` verificam os limites do carregamento de configuração e da inicialização. Executar na raiz do checkout com o ambiente virtual ativo:

```bash
python -m unittest discover -s nexus_integrado/tests -p 'test_local_pilot_preflight.py' -v
python -m unittest discover -s nexus_integrado/tests -p 'test_run_local_pilot.py' -v
```

O ensaio de `/healthz` com supervisor desabilitado cobre o processo Gunicorn real, mas não o teste operacional integrado. O diagnóstico PowerShell requer validação no Windows do operador; a validação Linux não o executa. Esta mudança não corrige nem oculta falhas anteriores da suíte geral.

### Retorno OAuth no Windows

Para o perfil `--localhost-tls`, execute no Windows, em primeiro plano, com Python 3.11 ou superior:

```powershell
py -3 scripts/windows_local_tls_relay.py
```

O processo escuta exclusivamente em `127.0.0.1:443` e encaminha os bytes de TLS para `127.0.0.1:8765`. O WSL precisa ter o encaminhamento localhost funcionando. O navegador deve validar o certificado de `localhost`. Confira a origem e o emissor esperado antes de iniciar o login. O processo termina com Ctrl+C. Se uma porta já estiver ocupada, preserve o serviço existente. O encaminhador não é instalado como serviço.

O retorno da autenticação Google chega pelo navegador do operador. Um webhook enviado pelos servidores da Meta precisa de um endereço HTTPS que a Meta consiga alcançar. Manter o piloto no loopback permite o primeiro fluxo.

No ensaio acompanhado em Windows/WSL, o cliente Windows verificou o certificado por uma autoridade privada fornecida apenas ao processo de teste. O NEXUS respondeu `200` em `/healthz` por TLS 1.3. Nome incorreto, emissor fora da lista confiável e HTTP sem TLS foram recusados. Com as opções desligadas, login e retornos READ/WRITE responderam `503` conforme previsto. O listener temporário e o processo WSL foram encerrados ao final.
