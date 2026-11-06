# LINK 2.5 — parada e reconexão dos adaptadores

Base preservada: PR #224, commit `8d114c3887ae3efaab4242b8783c6eb637049ca5`.
**Ambiente desta execução: Linux isolado, Python 3.13.5, websockets 16.0.
Não houve instalação no Windows nem conexão dos chats reais.**

## Falhas reproduzidas

Os 47 testes anteriores passaram. Seis testes adicionais falharam antes da
correção, todos por ultrapassar o prazo de encerramento esperado:

- O sinal `stop` não interrompia uma conexão aberta e ociosa, tanto no executor
  quanto no coordenador. Só era observado entre tentativas de conexão.
- Uma rejeição de credencial era tratada como falha transitória, fazendo o
  adaptador tentar novamente em vez de informar o bloqueio.
- `PermissionError`/`TimeoutError` originados na função autorizada do executor
  ou coordenador eram capturados como erros de rede. Isso podia causar nova
  tentativa de execução de uma tarefa cuja função havia falhado.

A reprodução usou sockets reais locais e callbacks de teste, sem dados reais.

## Correções implementadas

`lifecycle.py` centraliza a política utilizada pelos dois adaptadores:

1. `stop` interrompe cooperativamente sessão ativa ou espera de reconexão;
   as tarefas assíncronas criadas pelo adaptador são canceladas e aguardadas.
2. Rejeição de política/autenticação (1008) encerra a execução com erro.
   Erros de protocolo também não causam repetição automática. Somente falhas
   transitórias de transporte recebem nova tentativa, com espera progressiva.
3. Erros da função autorizada são separados em `CallbackFailed`, sem imprimir
   dados da tarefa, tokens ou o texto da exceção original. A tarefa permanece
   sem ACK; essa execução do adaptador termina e requer correção/retomada
   explícita. Erro local de permissão também não é tratado como queda de rede.
4. Os limites de abertura/fechamento da conexão ficam explícitos nos SDKs.
   Resultados/decisões já gravados continuam sendo reutilizados após reconexão.

## Evidência executada

- 56 arquivos da distribuição 2.4 conferidos por SHA-256 antes do trabalho.
- Base: 47/47 testes PASS.
- Regressões antes da correção: 6 testes falharam por timeout.
- Após a correção: **64/64 testes PASS**, em uma execução completa de
  `python -W error::ResourceWarning -m unittest discover -s link_local -p 'test_*.py' -v`.
- Os 17 novos testes cobrem parada conectada/ociosa, parada durante callback
  cooperativo, parada durante espera, cancelamento externo, rejeição de chave,
  identidade já conectada, erro da função, erro de acesso ao checkpoint,
  reinício do listener e retomada com resultado/decisão já persistidos.
- As duas provas anteriores com processos independentes continuam incluídas
  na suíte de isolamento; os programas são fixtures, não agentes de chats.
- Nas novas provas de reconexão foi reiniciado o listener WebSocket local,
  **não o Windows**. Nos testes de tarefa cancelada/falha não foi registrado
  ACK falso. Nos testes de resultado/decisão persistidos, a função foi chamada
  uma vez e apenas uma resposta correlacionada ficou gravada.

Logs: `evidence_session25/baseline.log`, `lifecycle_before.log`,
`lifecycle_fixed.log`, `lifecycle_expanded.log`, `final_tests.log`.

## Limites que permanecem

Cancelamento é cooperativo: uma função síncrona que bloqueia o event loop ou
uma corrotina que ignora cancelamento não pode ser interrompida com segurança
por esta política. Cancelar uma função não desfaz seus efeitos externos.
Continua sendo exigida idempotência própria/ledger para efeitos externos,
especialmente se houver queda antes de gravar o resultado. Não é garantia de
execução exatamente uma vez. Funções com efeitos críticos não devem ser
integradas sem um contrato de execução e recuperação específico.

O Browser retornou ausência de contexto de origem. O terminal disponível é
Linux, não o PC. Download de PowerShell por fontes oficiais foi tentado por
rotas distintas, sem sucesso; nenhum binário alternativo foi executado.
Scripts PowerShell, Agendador, ACLs, reboot e instalação Windows seguem não
validados. Não foi criada/ativada tarefa horária no computador nesta sessão.

Fase 1 continua pendente: servidor efetivamente instalado no Windows e
Skynet/Analista reais com interfaces autenticadas comprovadas. Chaves locais
e nomes não identificam os chats. Não há conector de chats inventado nesta
entrega. Engenheiro real e expansão ficam condicionados a essa validação.

Sem merge, deploy, contratação, Render/Meta/Google ou alteração de produção.
SQLite segue em texto claro, segredos do mesmo usuário não isolam processos,
a auditoria não é imutável e o pacote não deve receber dados de pacientes.

## Referências primárias da implementação

- Python 3.13, Coroutines and Tasks, cancelamento e limpeza em `finally`:
  https://docs.python.org/3.13/library/asyncio-task.html
- websockets 16.0, ConnectionClosed, quadros recebidos/enviados e close codes:
  https://websockets.readthedocs.io/en/16.0/reference/exceptions.html

As referências não comprovam execução no Windows; a evidência acima é local.
