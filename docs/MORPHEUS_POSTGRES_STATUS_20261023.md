# PostgreSQL: evidência atual e verificação de limpeza — 23/10/2026

## Evidência reconferida

Os jobs do PR #61 foram lidos diretamente nesta revisão, incluindo logs e
confirmação de encerramento dos clusters. A indicação histórica de testes PG
"não executados" nos PRs #41/#59 foi superada por estas execuções:

| Conjunto | Prova | Execução / job |
| --- | --- | --- |
| OAuth v2 original | 11 testes PostgreSQL 16.15 + 103 controles offline PASS | [39942755956](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39942755956), job 120377945425 |
| Recibos originais #41 | 9 testes PostgreSQL PASS | [39944023677](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39944023677), job 120382137589 |
| Webhook d74c1ca | 10 testes PostgreSQL PASS | mesma execução, job 120382137307 |

São três conjuntos isolados, não uma integração E2E única. OAuth v2 não cobre
a composição OIDC mais recente da Skynet. Recibos ainda não estão ligados ao
runtime, e assinaturas/payloads dos testes são fictícios. As fontes da prova
estão no PR #61, HEAD `210167bde36910de06f71f818b9d978fbfe10a87`.

## Render observado em 23/10, 08:29–08:30 São Paulo

- HEAD de laboratório: `d74c1ca5799f0d788c6a2b5f5ff10f282f723c85`.
- Deploy live novo: `dep-dbdka3on74is7393g2ag`, terminado às 11:30:00 UTC,
  mesmo commit. Este revisor não alterou configuração nem reiniciou o serviço.
- Log privado 11:29:57.297 UTC: banco conectado, tabelas presentes; 8 inbound,
  1 sent, 1 delivered; `actual_meta_delivery_proven=false`.
- Log privado 11:29:57.648 UTC: `NEXUS_FAMILY_PG_SMOKE result=passed patients=4
  doctor_readonly=true conflict_rejected=true synthetic_rows=0`.

O código desse smoke faz DDL explícita e exercita quatro participantes
fictícios em uma transação revertida. O conflito de vaga é reproduzido
sequencialmente nessa função; o log não comprova concorrência entre processos.
As contagens do inbox continuam sem correlacionar a resposta ao recibo Meta.

## Lacuna corrigida neste PR

Antes, `durable_synthetic_bookings` retornava a constante zero após chamar
rollback. O log acima demonstra que o smoke concluiu, mas não contém uma
consulta independente de ausência de resíduos após rollback.

Agora `family_pilot_pg_smoke.py`:

- lê contagens somente da clínica sintética em cinco tabelas antes do teste;
- recusa namespace sintético previamente ocupado, sem apagar os registros;
- após rollback/fechamento, abre outra conexão e transação REPEATABLE READ,
  READ ONLY para contar contatos, comandos administrativos, sessões, reservas
  e eventos da clínica sintética;
- só retorna `cleanup_verified=true` e zero linhas quando essas leituras
  confirmam o resultado; erro de leitura ou resíduo impede sucesso;
- fecha a conexão mesmo se o rollback levantar exceção.

As consultas filtram clínica com parâmetro; identificadores de tabela são
constantes. Nenhum dado clínico, telefone ou conteúdo é incluído no resultado.
Não há DELETE, tentativa de "limpar" dados, novas tabelas ou mudança no HMAC.
O bootstrap DDL anterior permanece; esta alteração não foi aplicada no Render.
A observação prova o snapshot consultado, não impede futuras escritas de outro
processo. O teste continua revertendo dados e não comprova commit durável de
agendamentos nem operações Google Calendar.

## Validação da alteração

**Sete testes offline PASS**, usando SQLite com adaptação explícita de SQL:
leitura independente após rollback; resíduos prévios em cada tabela; resíduo
confirmado após rollback; falha da leitura final; preservação de outra clínica;
falha do fluxo com rollback; falha do rollback com fechamento da conexão.

**2.646 testes PASS** na composição local #59 `6e06fc2` + cinco testes #39
`bbe8dab` + esta alteração. 111 módulos atuais e 231 testes históricos, sem
falhas/erros/skips. Verificação de hashes confirma que apenas o arquivo de
smoke foi alterado entre os 441 blobs da composição anterior; o teste é novo.
Grupos: 555, 398, 566, 462, 434 e 231. Python 3.12.14.

Reprodução em `nexus_integrado`:

```bash
python -m unittest tests.test_family_pilot_pg_smoke_cleanup -v
python scripts/run_test_shards.py
```

O resultado completo verde depende dos cinco testes corrigidos no #39;
nenhum arquivo desse PR foi copiado para a branch #59. A validação desta
alteração ainda é offline: os 30 casos PostgreSQL citados acima executaram
fontes anteriores, não esta correção. Não reapresentá-los como prova do patch.

Sintaxe PostgreSQL conferida na [documentação oficial SET TRANSACTION](https://www.postgresql.org/docs/16/sql-set-transaction.html).

Próximo passo: revisar o patch e validar a nova consulta de limpeza com
PostgreSQL real em laboratório, preservando as cópias imutáveis do PR #61.
Depois, integrar assinatura/commit/aceite/recibo numa prova única e concluir
OAuth/Calendar com as autorizações aplicáveis. Arquivos reservados pela Skynet
e contrato documental da Trinity não foram alterados.
