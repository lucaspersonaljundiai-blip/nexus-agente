# NEXUS V8 — evidências de auditoria (fases 1 e 2)

PR #332, branch fix/v8-auditoria-infra-concorrencia, base work/v8-stabilization-20261119.

## Evidência confirmada em 04/12/2026

### Commit 9b1822464d57adca89a94b820869bc05efdafa03
[GitHub Actions](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/47301228491) — job 144932984312.
Log verificado:
```
V8_STARTUP_MIGRATION_BLOCKED
V8_CONCURRENT_INGRESS patients=10 independent_backends=10 messages=20
V8_CONCURRENT_INGRESS patients=30 independent_backends=30 messages=60
V8_CONCURRENT_INGRESS patients=50 independent_backends=50 messages=100
V8_STARTUP_SCHEMA_NOT_READY
31 passed, 5 subtests passed in 25.25s
```
Todos os cinco workflows do PR nesta revisão concluídos com sucesso.

### Commit ff2414194879c686703e52f99cc68224fd68b161
[GitHub Actions](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/47301590342) — job 144934199358.
Log verificado:
```
V8_CONCURRENT_INGRESS patients=10 independent_backends=10 messages=20
V8_CONCURRENT_INGRESS patients=30 independent_backends=30 messages=60
V8_CONCURRENT_INGRESS patients=50 independent_backends=50 messages=100
V8_BOOKING_PROVIDER connections=50 confirmed=1 writes=1 losers=49
V8_BOOKING_CLAIM connections=50 claimed=1 conflicts=49
V8_CALENDAR_LOCK connections=50 winners=1 blocked=49
35 passed, 5 subtests passed in 19.89s
```
Os cinco workflows concluíram com sucesso. PostgreSQL real descartável, remetentes sintéticos, Google simulado (nenhuma chamada a provedor). O teste de timeout preserva WRITE_ATTEMPTED e impede reenvio e segunda reserva; não prova reconciliação automática de falhas definitivas.

## Estado e limites
- Startup multi-paciente: falha de migração solicitada e schema/ACL mínima indisponível impedem inicialização; validação completa de toda revisão/migração opcional não demonstrada.
- CI dedicado executa regressão de estados, testes de startup e concorrência, exige casos críticos e rejeita skips; gate histórico preservado. Cobertura de 80% para módulo de migração/startup acrescentada no commit d634f87b324f748873b9e1e676064434ef652228, ainda não verificada neste documento.
- Disputa de um horário e lock do calendário comprovados em banco descartável. O fluxo V6 retorna PENDING para os 49 perdedores no executor, enquanto o ledger retorna CONFLICT. Não comprova resposta final ao paciente ou cancelamento concorrente real.
- Proteção administrativa das branches e exigência dos checks não confirmadas; configurar/verificar no GitHub antes de merge de produção.
- Nenhum merge/deploy executado nesta auditoria. Render observado com autoDeploy desativado.
- Itens 13–25 não implementados nesta revisão. Não homologar lançamento comercial.
