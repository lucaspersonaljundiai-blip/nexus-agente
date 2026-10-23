# Isolamento entre clínicas — primeiro bloco da diretriz Trinity

Em 23/10/2026, **16:56:08–16:56:31 de Brasília**, passaram **9 testes novos em
PostgreSQL 16.15 real**, zero falhas, erros ou pulados. Zero esquemas de fixture
restantes; VM encerrada e porta loopback fechada. Log individual e JSON estão
em `docs/evidence/morpheus-multiclinic-pg-20261023*`.

Base: `646d6fee1f3a8ff44c634b2ab9305314aa01408c`. Reuso do runner/fixture Morpheus
e builder Trinity, sem modificar módulos ou branches alheios. Os 13 casos de
criação anteriores não foram reexecutados nem contados como novos. O wrapper
substitui somente a fábrica de suíte; preserva guardas, pins e ciclo da VM.

## Cobertura adicional

- Duas clínicas usam os mesmos IDs de reserva e chave de horário em paralelo;
  ambas gravam com eventos distintos e consultas PG separadas.
- Uma clínica não lê nem finaliza a reserva da outra.
- Falha de commit da finalização em uma clínica preserva a outra.
- Grant de outra clínica ou calendário errado impede chamada ao provedor e
  confirmação; verifica também o estado persistido resultante.
- Recibo assinado roteado à outra clínica não confirma a resposta original;
  recibo pela rota correta confirma depois, sem segundo envio fictício.
- Mesmo provider ID e mesmo digest de contato não atravessam a clínica,
  incluindo três recibos concorrentes com deduplicação PG.
- Clínica errada não consome resposta enfileirada; a correta ainda consegue
  fazer sua única tentativa autorizada fictícia.

## Reprodução

Dependências e obtenção da imagem/pacotes: `MORPHEUS_PUBLISHED_BOOKING_PG_20261023.md`.
Com Python/psycopg e imagem descartável construída pelo builder já publicado:

```sh
python tools/run_morpheus_multiclinic_pg.py \
  --package-root /tmp/nexus-pg-packages --vm-dir /tmp/morpheus-booking-image \
  --output /tmp/morpheus-multiclinic-result \
  --opt-in morpheus-published-booking-qemu-v1
```

O runner original verifica 314 blobs; o manifesto adicional fixa suíte, wrapper,
runner e manifesto original. O JSON publicado acrescenta identificação da suíte
e pins adicionais ao resultado bruto, cujo SHA-256 também foi registrado.
Uma tentativa inicial de preparação rejeitou imagem incompleta antes de iniciar
VM. A primeira execução detectou que a fixture não cadastrava o contato da
segunda clínica; o caminho protegido retornou 503. Corrigida apenas a fixture,
os nove casos foram reexecutados e passaram. Nenhum código do produto alterado.

## Limites e lacunas seguintes

Google e Meta são fictícios; grants e consentimentos são fixtures. A prova cobre
escopo por clínica nas consultas/mutações e contratos de integração, **não** login
real, autorização HTTP, RLS PostgreSQL ou isolamento de produção. Banco em RAM
não comprova recuperação após crash/reinício. Não valida sobreposição de
intervalos, journal durável de remarcação/cancelamento nem aviso ao médico.
Essas são as próximas lacunas, além do E2E real dependente da Skynet.

Não houve merge, deploy, CI/dispatch, escrita em Calendar real, WhatsApp real,
mudança Render ou custo cloud. Nenhum gate de aceite E2E foi promovido.
