# Reexecução do piloto e correção da suíte — 24/10/2026

## Resultado

Snapshot do PR #86 em `f7c82ab1672ff6e63320ba172764e8b22a56e08d`, obtido pelo conector GitHub e conferido por hashes de blobs. A cópia final preserva 241 dos 243 arquivos da origem e altera somente `verify_pilot_flow.py` e `tests/test_offer_delivery_gate.py`; os demais arquivos novos desta entrega são evidências. Python 3.12.14 em Linux/POSIX. Execução local com SQLite, HTTP loopback e provedores simulados.

| Execução | Resultado |
| --- | --- |
| Antes da correção, grupo 3 da suíte particionada | 197 testes; 14 falhas em `test_offer_delivery_gate.py` |
| Depois da correção, módulo de revalidação | 17 testes aprovados |
| Suíte particionada completa depois da correção | 1.330 testes; todos os 6 grupos com exit 0 |
| Verificador do piloto com seleção padrão atualizada | 628 testes; 0 falhas, 0 erros, 0 skips |
| Cenário completo dos quatro participantes | `passed_offline`; 3 eventos simulados ativos; 0 inconsistências |

As contagens se sobrepõem: **não somar 1.330 + 628 + 17**. A suíte particionada contém 231 testes históricos e 1.099 atuais. Seu runner registra totais/códigos de saída por grupo; o relatório JSON do verificador registra os contadores detalhados da seleção de 628.

## Problema e mudança

O padrão do piloto passou a `single_slot=True`. Doze testes de menus antigos pressupunham que a alternativa `extra` fosse ofertada, sem escolher explicitamente o modo multivaga; falhavam antes de testar revalidação. Dois testes HTTP bloqueavam `extra`, que não constava da oferta de uma vaga, e esperavam incorretamente invalidar `d1`.

Os testes unitários de compatibilidade agora escolhem `single_slot=False` explicitamente, inclusive após reinício, preservando todas as asserções de invalidação do menu. Os testes HTTP mantêm o padrão do produto, verificam que apenas `d1` foi ofertada e bloqueiam essa vaga antes de claim/ack. Um controle positivo adicional prova que bloquear uma alternativa não ofertada não invalida o convite e não envia mensagens.

O verificador principal omitia sete módulos relevantes (seis de política/fixture/concorrência e o de revalidação). Eles agora integram tanto a execução padrão quanto as escolhas de `--suite`. Nenhum código do motor de agendamento, política, transporte ou provedor foi alterado.

## Reprodução

Na pasta `nexus_integrado` da branch desta entrega:

```sh
PYTHONDONTWRITEBYTECODE=1 python run_tests_partitioned.py
PYTHONDONTWRITEBYTECODE=1 python verify_pilot_flow.py --report-dir /tmp/nexus-pilot-verification
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:tests python -m unittest -v test_offer_delivery_gate
```

`full-suite.log` contém a execução completa posterior; `baseline-failures.log` conserva a reprodução das 14 falhas com caminho local e tokens fictícios sanitizados. `verification.json` inclui hashes SHA-256 dos arquivos Python importados e da fixture. `source-manifest.json` associa os dois arquivos alterados aos blobs da origem e aos efetivamente executados. `scenario.json` conserva o resultado do cenário.

## Comportamento demonstrado

Ana cancela H1; Bruno aceita H1 e libera H2; Carla aceita H2 e libera H3; Diego, da espera, ocupa H3. Há duas antecipações automáticas, uma vaga recuperada e um novo agendamento. Replay conserva o resultado. A fase anterior à confirmação externa simulada continua `pending_external`. Não se contou antecipação como nova consulta nem se calculou receita fictícia.

## Limites e próximo bloqueio

Esta execução remove a lacuna de reexecução local integrada do PR #86 e corrige a suíte, mas não certifica o fluxo externo. **Issue #47 continua sem comprovação E2E integral (0/10).** Não houve PostgreSQL real, Meta/WhatsApp real, OAuth do servidor, Google Calendar real, mensagem ao paciente/profissional, CI remota, merge, deploy, alteração de credenciais ou custo novo. O serviço Render consultado continua no commit `c2d1646eef5079707abad11f86fe20a087cea07c`, deploy `dep-dbdvrjss728c738mttm0`, com autodeploy desligado.

O próximo bloqueio de integração continua sendo ligar pedido/oferta/confirmação autenticados à persistência durável, gravação Google e recibo da resposta da mesma jornada. A correção é entregue em branch própria baseada no PR #86, sem mover a branch do autor nem interferir nos arquivos em desenvolvimento no PR #87. Revisão e integração desta entrega permanecem pendentes; o relatório não substitui aprovação humana ou prova externa.
