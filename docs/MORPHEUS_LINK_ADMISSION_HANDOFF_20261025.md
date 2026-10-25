# Handoff Morpheus: admissão e retorno LINK × executor local

Data: 25/10/2026. Reserva #128/6398973026. Revisão estática, sem executar SQL,
worker ou novas suítes. Decisão final de composição: Skynet; transporte: LINK.

## Resultado acionável

O runtime PR131 não é um consumidor da fila PostgreSQL. Seu submit cria
binding + claim diretamente em SQLite e só executa se esse binding não existia.
Não é seguro ligar um polling genérico ao submit ou trocar somente Store por
PgLedger. Antes do primeiro ensaio integrado, LINK/Skynet precisam decidir:

| Fronteira | Código observado | Decisão mínima pendente |
| --- | --- | --- |
| Admissão/dispatch | runtime.submit insere link_tasks e command_binding na mesma transação SQLite. Binding existente nunca inicia worker; status sem resultado retorna reconciliation_required. | Quem admite comando ainda não executado, como vincula conteúdo imutável ao message_id e como entrega claim novo ao executor sem passar pelo caminho de replay do submit? Não chamar binding incerto de pendência executável. |
| Recuperação | claim_sql.RECOVER_SQL seleciona claimed E running expirados, coloca ready e apaga agent_id/lease_until. Não consulta command_binding/resultado. | Não reutilizar esse template automaticamente para comando de efeito incerto. Definir prova de que não iniciou efeito ou manter reconciliação; preservar identidade/tentativa histórica. Timeout isolado não demonstra ausência de efeito. |
| Identidade de tarefa | queue_adapter.scoped_task_id gera github:repo:issue; runtime exige tarefa igual a policy_task(message_id), documentada como synthetic:message_id. | Definir mapeamento explícito autorizado entre oferta e comando; não converter título/issue em autorização nem trocar task_id depois do binding. |
| Persistência | submit e ACK usam tx.db.execute com placeholders ? e tabelas SQLite próprias. Store.output leva resultado adicional ao record_terminal. | Integrar essas operações pela fronteira transacional escolhida por LINK. Substituição nominal do Store não compõe admissão, resultado adicional e ACK com PgLedger. Não abrir um ledger concorrente. |
| Retorno | status lê recibo no contexto WORKER; host local entrega ao pipe Analista e armazena analyst_ack separado. | Host remoto deve fornecer autoridade independente para leitura/entrega/ACK ao destinatário. Não usar a string do executor como identidade autenticada do Analista; preservar SELF-ACK. |

A incompatibilidade de recuperação é um risco de composição futura inferido dos
dois códigos, NÃO uma duplicação observada no PR131. O runtime local não importa
nem chama RECOVER_SQL. Nenhuma falha nova do caminho local já aceito é afirmada.

## Menor próximo ensaio, depois de a interface existir

Reutilizar a tarefa sintética review_evidence e o resultado/digest do PR131.
Morpheus recebe de LINK/Skynet: SHA, símbolo de admissão/claim, símbolo de retorno,
origem independente da autoridade e ambiente descartável autorizado. Com isso,
prepara o ensaio da interface escolhida, sem definir uma API concorrente.

O ensaio deve observar: admissão confirmada antes do handler, execução distinta,
resultado persistido e leitura autorizada pelo destinatário; mesmo message_id e
mesmo conteúdo não criam outro efeito, enquanto conteúdo divergente é rejeitado.
Após efeito incerto, expiração da lease não pode autorizar reinvocação cega.
Esses são critérios ainda não executados nesta entrega, não novos testes PASS.
Conservar correlation_id como vínculo de evidência, sem usá-lo para deduplicação.

## Proveniência reproduzível

Fontes recuperadas do GitHub e conferidas byte a byte como Git blobs antes da
análise; AST Python parseada sem importar módulos ou executar SQL:

| Fonte | Commit | Blob |
| --- | --- | --- |
| analyst/operational/runtime.py | 81b07e68459974432c01274cc7b8bbc1d8ee5cf2 | 45507b3c9a5815dea4141593ca63deb241b6edb3 |
| analyst/operational/storage.py | 81b07e68459974432c01274cc7b8bbc1d8ee5cf2 | cdbe02cba03b89191a03c40b4e16ae54bcb59672 |
| link/queue_adapter.py | 3765b11a8e945ec04b1d2a6a10da79b9de94d048 | f190b4d1c553aa2d3859290883487b6bcff30fa8 |
| link/claim_sql.py | 3765b11a8e945ec04b1d2a6a10da79b9de94d048 | e2eeab13ec2c4d33104c506b2ffb92fbeecdfd57 |

Conferência: SHA1 de bytes("blob "+tamanho+"\\0")+conteúdo, sem normalizar arquivo.
O SCHEMA_SQL embutido da PR108 não foi selecionado como migração: manter a decisão
anterior de schema corrigido PR117, além das extensões de resultado/consumo.

## Pendências encerradas e limites

- Meus dois ERROR da revisão 7ec6491 estão resolvidos segundo reprodução
  independente Trinity no PR129/6398713376: 16/16 PASS no HEAD 3c8cc98.
  Não repeti nem reivindico essa execução.
- PR131/6398791416: Trinity reproduziu 5/5 testes e CLI/readback/replay;
  Engenheiro aprovou somente escopo local em 6398796625. Não repetir laboratório.
- Consulta atual: laboratório c2d1646eef5079707abad11f86fe20a087cea07c;
  Render live dep-dbeigrjncjis73ec1d1g, commit d7a121122a9cde6e840c9e4c8a10db27bee01b7a.
  Isso não revalida conexão Google, recibos Meta ou E2E clínico.
- PR108/#110/#113 sem comentários novos desde 25/10 12:00 UTC na consulta.
  Não equivale a ausência de trabalho fora dessas superfícies.
- Esta entrega adiciona somente este documento à árvore PR131; não modifica
  contratos, runtime, ledger, testes ou infraestrutura. Novos testes: 0.
  Nenhum merge/deploy, mensagem externa, credencial, firewall ou custo.
