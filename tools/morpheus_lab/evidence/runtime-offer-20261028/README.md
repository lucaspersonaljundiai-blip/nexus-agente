# Contratos offline do piloto — 28/10/2026

Base de produto Skynet: `496dfc8a0e61f6513ed1a3bae83b95c232aec41a`. Proposta: PR #174. Referências: #46, #86 e #171.

## Correção

Após a adoção de `google_service_scram_pg.connect_service`, seis módulos de testes ainda substituíam o pacote `psycopg` inteiro. A substituição quebrava imports antes de alcançar o fluxo testado; nas verificações negativas, o mock antigo já não interceptava a fábrica realmente usada pelo produto.

As fixtures agora simulam diretamente `connect_service` e devolvem os mesmos doubles transacionais. Foram preservadas as assertivas de rollback, consentimento, deduplicação, journal, ausência de DDL no request e commit antes do envio. Verificações negativas usam a fábrica efetiva e exigem que ela não seja chamada. O teste WSGI também confere DSN e timeouts. Nenhum módulo de produto, configuração ou workflow foi alterado.

O runner não instala um adaptador global de compatibilidade. Os contratos SCRAM continuam exercitando a fábrica real com doubles do driver, separadamente. Isso não comprova autenticação negociada em rede.

## Resultado atual

| Grupo executado no mesmo runner | Testes distintos | Resultado |
|---|---:|---|
| WSGI/HMAC, snapshots, vencimento durante INSERT, journal Calendar e montagem Meta | 52 | PASS |
| Envio, consentimento, proveniência, ausência de DDL, recibos e composição host/Calendar | 73 | PASS |
| Limites exatos de 299/300 segundos | 4 | PASS |
| Fábrica SCRAM e seus consumidores | 14 | PASS |

**143 testes distintos, zero falhas, erros ou skips** na execução conjunta atual, com evidência em `result.json` e `validation.log`. Não somar as execuções focais ou resultados históricos a esses 143.

A etapa de envio reproduziu **73 testes com 18 erros, incluindo subtestes**, antes da migração das quatro fixtures restantes. Depois, os mesmos 73 passaram pelo `python -m unittest` direto. Logs: `../sender-contracts-20261028/baseline.log` e `focused.log`. A etapa anterior de dois módulos reproduziu 2 falhas de subtestes e 9 erros em 14 testes (`fixture_baseline.log`); `native_unittest.log` preserva os 70 testes daquela etapa. `baseline.log` é uma evidência histórica ainda anterior.

Os testes de recibos usam SQLite local e verificam aceitação versus entrega, duplicatas, ordem dos estados, isolamento e persistência após reabertura da conexão. A composição host/Calendar usa o runtime/journal com SQLite e um peer HTTPS simulado. Não é uma jornada externa única nem evidência de locks/ACL PostgreSQL. O teste de envio incerto verifica uma tentativa e `retry_allowed=False`; não constitui prova de entrega ao dispositivo.

Os quatro casos de fronteira verificam confirmação aos 299 segundos e replay único, rejeição aos 300 após restauração de sessão serializada, seleção vencida e rollback após espera por INSERT. São doubles SQL, não reinício de processo/banco. O caminho Meta já passa 300 segundos; a configuração implantada do caminho Calendar separado não foi inspecionada.

## Reprodução

Da raiz desta PR, com as dependências do repositório instaladas:

```bash
PYTHONDONTWRITEBYTECODE=1 python tools/morpheus_lab/verify_runtime_offer_300.py
```

Para reproduzir somente os 73 contratos de envio e composição pelo comando normal:

```bash
PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH=.:nexus_integrado:nexus_integrado/tests \
python -m unittest -v \
  test_family_pilot_pg \
  test_family_confirmation_provenance \
  test_family_pilot_no_runtime_ddl \
  test_family_pilot_interactive_bound \
  test_family_pilot_receipts \
  test_runtime_chain \
  test_family_host
```

Python 3.12.14, psycopg 3.3.6 e libpq 18.6 reutilizados do ambiente local. Subprocessos sem configuração operacional herdada. No runner, sockets e conexões reais do driver são bloqueados. O manifesto verifica 378 blobs antes dos imports; seis fixtures modificadas preservam `base_git_blob_sha`. Os outros 372 arquivos continuam iguais à base. Esse manifesto não significa execução de todos os arquivos.

## Limites e continuidade

Suíte selecionada local; a suíte integral e CI remota não foram executadas. Não houve merge, deploy, alteração de serviço, banco hospedado, credencial ou configuração, mensagem real ou custo novo. PostgreSQL, Meta e Google reais não foram validados. Render não foi consultado nesta rodada.

A coleta manual da #171 já foi concluída e não deve ser repetida. A próxima dependência operacional permanece uma jornada M0 no host de integração autorizado, com oferta, escolha, confirmação, persistência, evento Google e recibo Meta correlacionados. Esta proposta não cria gate adicional nem promove critérios E2E.
