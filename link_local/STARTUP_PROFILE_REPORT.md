# LINK 2.6 — perfil fixo de inicialização

Base reutilizada: PR #224, commit `abf067a824e1fff09586302e50b624d24ec753df`.
Ambiente executado: Linux isolado, Python 3.13.5, websockets 16.0.
**Não foi instalado no Windows do responsável e nenhum chat real foi conectado.**

## Falha reproduzida

A configuração do serviço antigo (`python -m link_local.server`) ainda honrava
LINK_DB, LINK_KEYS_FILE e LINK_PORT herdados. A proteção dos testes da versão
2.4 não fixava a configuração do serviço agendado. Uma inspeção somente de
configuração, com caminhos descartáveis, mostrou o serviço selecionando outro
banco, outro arquivo de chaves e outra porta. Não foram criados esses arquivos
nem consultado qualquer banco real.

## Correção

- Novo ponto de entrada `installed_runtime.py`, restrito a server, health e probe.
- O perfil instalado exige Windows, a pasta esperada em LOCALAPPDATA e o
  interpretador da .venv dessa instalação. Exige também as opções -E e -s.
- Antes de importar o servidor ou a checagem, remove as configurações LINK/Python
  herdadas deste processo e fixa banco/chaves/pasta/porta 8765 na instalação.
- Instalador preparado para registrar as duas tarefas pelo novo ponto de entrada.
  Reconhece o comando antigo apenas para migração controlada de tarefa parada,
  mantendo as verificações anteriores de proprietário/diretório/privilégio.
- Coletor preparado para testar o mesmo perfil. O avaliador não declara o comando
  antigo como evidência de operação com o perfil fixo.
- A execução manual de desenvolvimento conserva a interface anterior; as opções
  de ambiente continuam disponíveis fora do perfil instalado.

## Evidências desta sessão

- ZIP 2.5 íntegro: hashes dos arquivos conferidos antes das alterações.
- Base: 64/64 testes PASS em 32,057 segundos.
- Nova suíte: **73/73 testes PASS** em 29,258 segundos, com ResourceWarning como erro.
- Nove testes adicionais: remoção de configurações e credenciais herdadas,
  preservação de variáveis essenciais do sistema, idempotência, raiz inválida,
  recusa fora da instalação, recusa de componente arbitrário, ordem de configuração
  antes da importação, rejeição do comando legado pelo avaliador e subprocesso
  com servidor real, ping autenticado e arquivos sentinela externos intactos.
- A prova entre processos testa o helper de configuração usado pelo perfil e o
  broker real em Linux, com porta efêmera de teste. Não testa Agendador/Windows.
  A recusa da entrada instalada no Linux é uma prova negativa, não instalação.
- Os dois ensaios entre processos anteriores continuam incluídos na suíte.

Logs: `evidence_session26/baseline.log`, `startup_before.log`, `profile_tests.log`
e `final_tests.log`. Nenhum log contém credenciais reais ou dados de pacientes.

## Limites e bloqueio operacional

Os scripts PowerShell alterados **não foram executados nem analisados por um
interpretador PowerShell** nesta sessão. Downloads oficiais tentados falharam.
As alterações de tarefas, ACLs e recuperação de falha continuam pendentes de
validação no Windows. Os testes Python não homologam esses efeitos de sistema.

Browser voltou a retornar ausência do contexto de origem. Não foi encontrado
executor Windows utilizável na consulta de plugins. O fluxo GitHub examinado
usa Ubuntu hospedado, não o computador do responsável, e exige orçamento
confirmado; ele não foi acionado. Não houve nova tarefa horária ativada no PC.

O próximo requisito continua sendo executar o instalador/verificador no Windows
com uma ferramenta realmente conectada a ele, seguido de integração autenticada
de Skynet e Analista reais. Não há API de chats inventada neste pacote.

O perfil fixo protege contra redirecionamento acidental por ambiente; não é
sandbox contra processos do mesmo usuário nem atestação da identidade de chats.
SQLite segue em texto claro; chaves sob o mesmo usuário não isolam seus processos.
Efeitos externos ainda exigem idempotência própria. Sem dados de pacientes,
merge, deploy, Render/Meta/Google ou contratação de serviços.

## Referência primária

Python 3.13, Command line and environment, opções -E e -s:
https://docs.python.org/3.13/using/cmdline.html
A referência explica as opções, mas não comprova execução no Windows.
