# LINK 2.4 - isolamento dos testes e respostas de controle

Base: PR #224, `e45d4bfb35cf65eeb5bac38b365cb3de3cd73c13`.
Escopo: corrigir riscos comprovados no codigo existente, sem trocar o transporte.
Ambiente desta execucao: Linux isolado, Python 3.13.5, websockets 16.0.
**Nao instalado no Windows do usuario. Nenhum chat real conectado.**

## Falhas reproduzidas antes da correcao

1. `local_smoke.py` herdava `LINK_DB` do processo pai. A substituicao apenas de
   `LINK_DATA_DIR` nao isolava o banco porque `LINK_DB` tem prioridade no servidor.
   Em uma reproducao com CAMINHOS DESCARTAVEIS, o teste criou tabelas e uma
   mensagem num banco sentinela fora de sua propria pasta temporaria; depois
   falhou. Nenhum banco do usuario ou dado de paciente foi usado.
2. O CLI podia imprimir uma mensagem pendente no lugar de `pong` ou da lista de
   agentes. A consulta de agentes sem permissao tambem terminava como sucesso.
   Tres testes novos reproduziram essas falhas. Um quarto verificou o novo
   prazo global de espera, cuja funcao ainda nao existia.

## Correcoes

- Ambiente dedicado para cada ensaio: remove variaveis LINK/Python herdadas,
  inclusive credenciais, e fixa explicitamente banco, chaves, porta e codigo
  dentro das pastas de teste. Conserva variaveis essenciais do sistema, como
  PATH, SystemRoot e TEMP. A filtragem nao distingue maiusculas/minusculas.
- Os dois ensaios usam esse ambiente. O ponto de entrada historico
  `link_local_smoke.py` encaminha ao mesmo ensaio isolado, sem manter uma copia
  divergente. Conexoes SQLite e pipes terminados sao fechados explicitamente.
- Consultas do CLI aguardam a resposta do tipo/ID esperado e tem prazo global.
  Mensagens que chegam antes nao sao confirmadas nem impressas pela consulta;
  permanecem persistidas para o consumidor. Erro de permissao retorna falha.

## Evidencia executada

- Integridade dos 40 arquivos do pacote 2.3 verificada por SHA-256.
- Base antes das alteracoes: 36/36 testes PASS.
- Depois: **47/47 testes PASS**, com ResourceWarning tratado como erro.
- Os 11 testes novos incluem 5 verificacoes do ambiente, 4 de controle do CLI
  e 2 ensaios reais entre processos iniciados com variaveis externas adversas.
- Nesses 2 ensaios, banco e arquivo de chaves sentinelas externos permaneceram
  identicos por SHA-256; nao surgiram arquivos extras. Foram usadas apenas
  chaves sinteticas. Reinicio do processo servidor, fila, encaminhamento,
  resposta correlacionada e ACK foram exercitados por programas de TESTE.
- Nao contar esses programas como Skynet, Analista ou Engenheiro reais.

Reproducao:

```text
python -W error::ResourceWarning -m unittest discover -s link_local -p "test_*.py" -v
```

Logs desta sessao no pacote: `evidence_session24/baseline_tests.log`,
`evidence_session24/isolation_before.log`, `evidence_session24/cli_before.log`
e `evidence_session24/final_tests.log`. Logs anteriores sao historicos.

## Limites e proximo requisito operacional

O Browser voltou a informar ausencia de contexto do navegador de origem.
A busca de integracoes nao revelou executor Windows utilizavel. Tentativas
limitadas de obter PowerShell oficial para analise local falharam no download;
nao foi usado runtime nao confiavel nem contornada protecao.

Os scripts PowerShell, Agendador, ACLs, recuperacao apos reboot do PC e as
interfaces autenticadas dos chats reais seguem nao comprovados. Nenhuma
instalacao ou rotina horaria foi ativada no computador nesta sessao. O proximo
requisito e execucao efetiva no Windows, com `windows-verification.json`,
seguida de integracao autorizada de Skynet e Analista reais.

A mesma branch em rascunho e preservada. Sem merge, deploy, novo servico pago,
Meta/Google ou alteracao de producao. Continuam valendo as restricoes do piloto:
sem dados de pacientes, SQLite em texto claro, credenciais acessiveis aos
processos do mesmo usuario e efeitos externos exigindo idempotencia propria.
