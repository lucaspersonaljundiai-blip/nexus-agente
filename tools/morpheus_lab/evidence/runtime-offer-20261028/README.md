# Contratos offline do piloto — 28/10/2026

Base de produto Skynet: `496dfc8a0e61f6513ed1a3bae83b95c232aec41a`. Proposta: PR #174. Referências: #46, #86 e #171.

## Problema corrigido

Os testes de ingestão Calendar e de erro de schema no WSGI substituíam o módulo `psycopg` inteiro. O produto passou a conectar pela fábrica `google_service_scram_pg.connect_service`, que importa partes reais do driver. Assim, os testes falhavam antes de alcançar as transações que deveriam verificar.

Nesta rodada, o comando normal dos dois módulos reproduziu **14 testes, 2 falhas de subtestes e 9 erros** (`fixture_baseline.log`). As duas fixtures agora substituem apenas `connect_service`, devolvendo os mesmos doubles transacionais. O teste WSGI também exige a chamada com a DSN e os timeouts esperados. Todas as assertivas anteriores de rollback, journal, deduplicação, assinatura e bloqueio de envio permanecem. Nenhum módulo de produto foi alterado.

O runner Morpheus deixou de instalar o adaptador global de compatibilidade. As fixtures corrigidas funcionam diretamente com `unittest`; os testes SCRAM continuam exercitando a fábrica real com doubles do driver, em escopo separado. O driver instalado não comprova autenticação negociada em rede.

## Resultado desta rodada

| Grupo | Testes distintos | Resultado |
|---|---:|---|
| WSGI/HMAC, snapshots, vencimento durante INSERT, journal Calendar e sender/recibos | 52 | PASS |
| Limites exatos de 299/300 segundos | 4 | PASS |
| Contratos da fábrica SCRAM e seus consumidores | 14 | PASS |

**70 testes distintos, zero falhas, erros ou skips**, executados em dois modos: `unittest` direto (`native_unittest.log`) e runner atualizado (`validation.log` / `result.json`). Os dois modos não somam 140 testes distintos. Não somar resultados de execuções anteriores ou da PR #86.

Os quatro casos de fronteira verificam confirmação aos 299 segundos e replay único; rejeição aos 300 após restauração de sessão serializada; seleção vencida; rollback de uma inserção cuja espera atravessa o prazo. São doubles SQL, não reinício real de processo/banco. O caminho Meta já passa 300 segundos. O caminho Calendar separado recebe o prazo da configuração administrativa; sua configuração implantada não foi inspecionada nesta rodada.

## Reprodução

Da raiz da árvore desta PR, com as dependências do repositório instaladas:

```bash
PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH=.:nexus_integrado:nexus_integrado/tests:tools/morpheus_lab \
python -m unittest -v \
  test_family_pilot_wsgi_ttl300 \
  test_family_pilot_offer_snapshot \
  test_family_pilot_post_insert_deadline \
  test_family_pilot_calendar_gate \
  test_operator_whatsapp_split_mount \
  test_runtime_offer_300 \
  test_google_service_scram_pg

PYTHONDONTWRITEBYTECODE=1 python tools/morpheus_lab/verify_runtime_offer_300.py
```

Python 3.12.14, psycopg 3.3.6, libpq 18.6 reutilizados do ambiente local. Os subprocessos foram executados sem configuração operacional herdada. No runner, sockets e conexões reais do driver ficam bloqueados, além do ambiente vazio. `source_manifest.json` verifica 378 blobs antes dos imports; os dois testes alterados também guardam `base_git_blob_sha` para comparação com a base Skynet. Os demais 376 arquivos do manifesto permanecem iguais à base. O manifesto não significa que todos esses arquivos foram executados.

`baseline.log` preserva a execução histórica anterior da PR; o baseline da correção atual é `fixture_baseline.log`. Os logs usam apenas fixtures sintéticas.

## Limites e continuidade

Não foi executada a suíte integral do repositório nem CI remota. A correção dos dois módulos não garante que todas as fixtures antigas do projeto estejam migradas. Não houve merge, deploy, alteração de serviço, banco, credencial ou configuração, mensagem real ou custo novo. Nenhuma conexão com PostgreSQL, Meta ou Google reais foi validada.

A coleta manual da #171 já foi concluída e não deve ser repetida. A próxima dependência operacional continua sendo uma jornada M0 no host de integração autorizado, com oferta, escolha, confirmação, persistência, evento Google e recibo Meta correlacionados. Esta entrega não cria gate adicional nem promove critérios E2E. Render não foi consultado nesta rodada.
