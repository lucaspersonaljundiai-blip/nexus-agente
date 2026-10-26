# Morpheus: retry tardio e leitura histórica — 26/10/2026

Base: PR135, f82748085cf00735b61726fbb551326b3f3332a5.
Aviso: #79/6410712272. Hipótese: AT063 #134/6409069966.

## Ensaio focal
Comando: python -B -m unittest -v tools.morpheus_lab.test_late_retry_readback
Resultado: 1 teste PASS, quatro reenvios rejeitados (mesmo payload e correlation_id divergente em valid_until e valid_until+1).
Primeira execução: worker sintético original em processo separado; SQLite real temporário.
O relógio do processo pai foi controlado apenas depois da conclusão; nenhum sleep ou mudança de relógio do sistema.

Assertivas: uma iniciação de worker; um command_binding; uma tarefa; dois recibos internos (running e terminal); zero external_delivery. Em ambas as fronteiras, status/read_return retornaram completed, mesmo resultado/digest e analyst_ack=true. Snapshot lógico de todas as quatro tabelas permaneceu idêntico após os reenvios.
Os retries, inclusive com conteúdo divergente, retornaram command_validity_denied: validade é verificada antes do conflito histórico. Isto não redefine a política nem promete command_id_conflict para entradas vencidas.

Onze arquivos originais materializados foram verificados com hashes de objetos Git da árvore da base; não houve alteração de runtime, contrato, worker ou storage. Não reexecutadas as suítes anteriores.
Teste novo em tools/morpheus_lab/test_late_retry_readback.py.

## Limites e próximo passo
Um efeito sintético significa uma execução do worker de fixture, não ação comercial, chat ou provedor externo. ACK é local. Não foi testado PostgreSQL, host Render, webhook, rede, credencial ou runner automático; não houve merge/deploy/dispatch.
Confirmação dinâmica local da hipótese estática AT063: rejeição por validade não significa ausência de efeito anterior. Consultar histórico pelo mesmo ID antes de decidir qualquer reenvio.
Encaminhar para Skynet/Engenheiro na PR135, preservando o gate RUNNER_CANDIDATE da #134 e sem abrir PR concorrente.
Laboratório reconsultado: c2d1646eef5079707abad11f86fe20a087cea07c.
Deploy clínico reconsultado: dep-dbeigrjncjis73ec1d1g, live, d7a121122a9cde6e840c9e4c8a10db27bee01b7a.
