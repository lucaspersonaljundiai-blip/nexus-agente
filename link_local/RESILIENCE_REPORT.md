# LINK 2.2 — verificacao executada nesta sessao

## Resultado e limite

Em 5 de novembro de 2026, a base da PR #224 foi reutilizada, nao reiniciada.
Base conferida: `c633c912278b81fbeb1e9068b369dc3e9d5560ec`.
Ambiente de execucao: Linux isolado, Python 3.13.5, websockets 16.0.
**Nao foi executado no Windows do responsavel. Nenhum chat real foi conectado.**

## Evidencias

- Pacote 2.1: arquivo ZIP e SHA256SUMS verificados; os cinco arquivos de codigo
  alterados coincidem com os blobs da base no GitHub.
- Antes da alteracao: 15/15 testes existentes e dois ensaios entre processos PASS.
- Quatro novos testes falharam antes da correcao. Eles reproduziram tres causas:
  limite de replay de 500 sem reposicao; tamanho de quadro insuficiente para
  texto Unicode permitido; resposta sem correlacao derrubando o coordenador.
  O quarto teste exigia a rejeicao persistente, ainda inexistente.
- Depois da correcao: **21/21 testes PASS** com ResourceWarning tratado como erro.
- `local_smoke.py`: PASS, incluindo reinicio do processo servidor, replay,
  ACK persistente, callback limitado e verificacao de saude.
- `handoff_smoke.py`: PASS com quatro processos independentes de TESTE:
  servidor, coordenador, executor e cliente. Tarefa, resposta correlacionada
  e ACKs persistentes. Isso NAO identifica os agentes dos chats.

## Mudancas verificadas

1. Uma fila de 525 mensagens e drenada na mesma conexao. Janela de no maximo
   32 entregas sem confirmacao; cada ACK ou rejeicao libera a proxima vaga.
   Um cliente lento nao fica no caminho de envio de outro cliente.
2. Limite de transporte compartilhado de 65536 bytes no servidor, cliente e
   SDKs. Corpo continua limitado a 4096 caracteres. Testado com 4096 caracteres
   Unicode fora do plano basico, cuja serializacao JSON ocupa mais de 8192 bytes.
3. Resposta sem delegacao correspondente e rejeitada de forma persistente,
   com motivo `unmatched_reply`, sem parar o coordenador. Outra tarefa valida
   e processada na sequencia.
4. Rejeicao nao e ACK de processamento. Apenas o destinatario pode rejeitar,
   rejeicao nao pode virar ACK e nao reaparece apos reinicializar o listener.
   Estado `rejected` fica consultavel pelo remetente e destinatario.
5. Contagem da verificacao horaria exclui rejeicoes terminadas. Auditoria
   acrescenta somente metadados da rejeicao, sem corpo nem credenciais.

## Reproducao

```text
python -W error::ResourceWarning -m unittest discover -s link_local -p "test_*.py" -v
python local_smoke.py
python handoff_smoke.py
```

Arquivos de evidencias no pacote: `evidence/baseline_tests.log`,
`evidence/regressions_before.log`, `evidence/final_tests.log`,
`evidence/final_process_smoke.log` e `evidence/final_handoff_smoke.log`.
Os testes usam dados sinteticos e chaves apenas de teste.

## Bloqueios reais que permanecem

- A ferramenta de Chrome retornou que falta o contexto do navegador de origem.
  As acoes de Browser expostas sao leitura de abas, nao PowerShell/terminal.
- O terminal utilizado acima e o container Linux, NAO Windows/WSL do usuario.
  Portanto nenhuma porta, processo, tarefa agendada ou reinicio do PC foi atestado.
- Nao ha, nesta sessao, conector autenticado comprovado para os chats reais de
  Skynet, Analista ou Engenheiro. Nomes e tokens locais nao sao tal comprovacao.
- Fase 1 real, Fase 2 real, expansao e operacao continua no PC permanecem abertas.
  O instalador preparado so configura inicio no login e verificacao horaria
  depois de executado e validado no Windows; sua execucao nao ocorreu aqui.

## Seguranca e semantica de execucao

A entrega e **pelo menos uma vez**, nao uma garantia de efeitos externos uma
unica vez. Se um callback externo concluir um efeito e o processo morrer antes
**de gravar seu resultado**, o adaptador pode repeti-lo. Executores reais devem
usar uma chave de idempotencia ou transacao/ledger para o efeito externo antes
de integrar a producao. Nao usar este piloto com dados de pacientes.

O banco permanece local em texto claro; as credenciais guardadas sob o mesmo
usuario Windows nao isolam processos desse usuario. A auditoria nao e imutavel.
Rejeicoes preservam os registros; nao removem mensagens nem credenciais.
Nenhum merge, deploy, servico pago, acesso a Meta/Google ou alteracao de producao
faz parte desta correcao.
