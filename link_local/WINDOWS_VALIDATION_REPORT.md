# LINK 2.3 - instalacao e verificacao operacional

Data: 2026-11-05. Base reutilizada: PR #224, commit
`7a9a229dd7af223be7246243ba37818815b9bddd`.

## Executado e comprovado nesta sessao

- Integridade dos 28 arquivos do ZIP 2.2 conferida por SHA-256.
- 21 testes existentes: PASS antes das alteracoes.
- 36 testes Python: PASS depois das alteracoes, com ResourceWarning como erro.
  Sao os 21 testes anteriores + 12 testes de avaliacao de observacoes Windows
  **sinteticas** + 3 testes de ping autenticado com sockets reais em loopback.
- Os dois ensaios `local_smoke.py` e `handoff_smoke.py`: PASS. Servidor e
  executores de teste em processos distintos, reinicio, fila, resposta e ACK.
- Ambiente real destes ensaios: Linux isolado, Python 3.13.5, websockets 16.0.
- O novo ping nao envia tarefas ao Analista, nao grava uma execucao horaria,
  nao confirma processamento de mensagens pendentes e tem timeout global.

## Preparado, mas NAO executado no Windows

O coletor PowerShell examina as duas tarefas do Agendador, comandos,
proprietario, privilegio, diretorio, trigger de login, intervalo horario,
ultimo resultado, processo da porta local e marcador de instalacao/reboot.
As observacoes ficam em arquivo local; nao publica segredos nem mensagens.
O avaliador Python produz verificacoes separadas de servidor, agendamento,
execucao agendada e recuperacao apos reboot. Ping manual nao vale como execucao
horaria. Uma tarefa homonima nao vale como nosso servico. Um teste com nomes
Skynet/Analista nao comprova os chats reais. `mission_complete` permanece false.

O instalador PowerShell foi revisado para:
- recusar execucao elevada, tarefas de outro proprietario/comando/diretorio,
  tarefas em execucao e porta ja ocupada;
- conferir AMBAS as tarefas antes de substituir qualquer uma delas;
- nao instalar dependencias sobre um ambiente anterior: uma mudanca de
  dependencia exige ambiente separado em vez de modificar o existente;
- restringir o arquivo de chaves ANTES de escrever novos segredos;
- guardar definicoes anteriores das tarefas e copias de codigo, e tentar
  restauracao em caso de falha de promocao, registro ou inicializacao;
- preservar bancos e credenciais mesmo no rollback; se uma etapa de rollback
  nao puder ser confirmada, emitir aviso em vez de alegar restauracao completa.

**Os scripts PowerShell, ACLs e o rollback Windows NAO foram executados ou
validados nesta sessao.** Os 36 testes nao incluem esses efeitos de sistema.
Nao ha interpretador PowerShell disponivel aqui; as tentativas de obter um
runtime oficial separado falharam. O pacote e uma proposta em rascunho,
nao uma instalacao Windows homologada.

## Como obter as evidencias no PC

No ZIP: executar `install-windows.ps1` em PowerShell normal, sem elevacao.
No repositorio: `install-link-windows.ps1` na branch da PR #224.
Depois, `verify-windows.ps1` no ZIP (ou `verify-link-windows.ps1` no repositorio).
`-RunTests` acrescenta a suite e os dois ensaios isolados; nenhum deles se
passa por um agente real. O coletor deve ser executado novamente apos reboot.
Nao desativar politicas de execucao, autenticacao ou protecoes do Windows.

Saidas locais: `windows-observation.json` e `windows-verification.json`, na
pasta de instalacao. Codigo de saida: 2 = verificacao falhou; 3 = ainda faltam
reboot/execucao agendada; 0 = somente criterios locais do transporte atendidos.
Mesmo 0 nao conclui a fase 1 de agentes reais. A observacao e diagnostica e
nao assinada: nao e prova criptografica contra adulteracao pelo usuario local.

## Limites preservados

Browser voltou a informar ausencia do contexto do navegador de origem.
Nenhum comando foi executado no PC do responsavel. A instalacao local,
o reinicio do Windows, a rotina horaria efetivamente agendada e as interfaces
reais autenticadas de Skynet/Analista/Engenheiro continuam nao comprovados.
Nao foi feito merge, deploy, alteracao em Render/Meta/Google ou novo gasto.
Nao usar com dados de pacientes. Credenciais no mesmo usuario Windows nao
isolam processos desse usuario. ACK do transporte nao garante efeito externo
exatamente uma vez; o executor real precisa de idempotencia propria.

## Referencias tecnicas primarias

- Microsoft Learn, New-ScheduledTaskSettingsSet (StartWhenAvailable):
  https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtasksettingsset
- Microsoft Learn, Set-Acl e SetAccessRuleProtection:
  https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.security/set-acl

A documentacao orienta a implementacao, mas nao substitui o teste Windows.
