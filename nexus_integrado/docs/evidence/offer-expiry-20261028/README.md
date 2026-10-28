# Piloto NEXUS — validade das ofertas

28/10/2026. Base fonte: `f767aef8c45fd842a647a418d93d4a6f91df64f0` (PR #86).
Regra: [decisão de produto na #47](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47#issuecomment-6398211611).

## Problema e correção

O laboratório de recuperação de vagas ainda usava TTL de 20 minutos, embora
a oferta de horário tivesse passado para 5 minutos. A regressão anterior à
correção executou 10 casos: 7 falhas e 3 sucessos, sem erros. O arquivo
`before.log` registra esse resultado. As falhas incluem primeira confirmação
aos 300 e 301 segundos de remarcação e novo agendamento, seleção antes do
limite seguida de confirmação tardia e expiração após reinício.

Agora a fixture exige 5 minutos e o laboratório passa o valor explicitamente
à criação inicial e à cascata. O vencimento armazenado não é recalculado no
reinício. Os bridges existentes rejeitam `now >= expires_at` antes de criar
uma operação nova no provedor mock; consulta original e banco mock não mudam.
O aceite a 299,999999 segundos continua válido.

## Resultado reproduzido

- `verification.json`: 186 testes em 7 módulos, 0 falhas, 0 erros, 0 skips;
  hashes SHA-256 das fontes efetivamente importadas e da fixture.
- `verification.log`: nomes e resultados dos testes, incluindo 13 novos casos.
- `scenario.json`: `passed_offline`, TTL observado `[300]`, duas antecipações,
  uma vaga recuperada, três eventos ativos no mock e nenhuma inconsistência.
- `provenance.json`: SHA da base exata e hashes Git dos arquivos desta entrega.

O `base_commit` emitido pelo verificador existente identifica a base histórica
original do cenário (`7b14d266...`), não o HEAD desta rodada. Use a base exata
acima, o commit que contém este diretório e os hashes para identificar a versão.

Reprodução na raiz `nexus_integrado` do commit entregue:

```bash
PYTHONDONTWRITEBYTECODE=1 python verify_pilot_flow.py \
  --report-dir /tmp/nexus-pilot-offer-expiry-20261028 \
  --suite test_pilot_offer_expiry.py test_pilot_flow_policy.py \
  test_pilot_fixture_contract.py test_cascade.py test_advance_bridge.py \
  test_booking_bridge.py test_pilot_patient_request_gate.py
```

O diretório de relatório deve ser novo. Python 3.12; biblioteca padrão,
SQLite e banco de fusos IANA. Fontes recuperadas no SHA fixo pelo GitHub
conectado e verificadas pelos hashes Git; não foi um clone completo ou CI.

## Limites

Somente cenário inicial/cascata do laboratório novo. Não muda o padrão legado
de outros consumidores, não migra prazos de ofertas existentes e não modifica
o prazo do desafio de autorização nem o prazo de resposta da lista de espera.
Uma confirmação já aceita no prazo e pendente de reconciliação não vira um
novo aceite apenas por replay posterior. O cenário não prova autenticação
WhatsApp, duas decisões na interface real ou escrita Google/PostgreSQL.

Não houve merge, deploy, mensagens, escrita em agenda real ou gastos. Não há
revisão independente ou aprovação E2E nesta evidência. O passo operacional
continua sendo uma jornada M0 com o runtime da Skynet, ambiente e identidades
de teste autorizados e evidências correlacionadas da mesma execução.
