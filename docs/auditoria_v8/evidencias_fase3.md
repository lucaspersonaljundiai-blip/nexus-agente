# NEXUS V8 — evidências da fase 3

Data: 2026-12-04. PR #332, base work/v8-stabilization-20261119.
Ambiente: GitHub Actions, PostgreSQL descartável real, provedores externos simulados. Sem merge/deploy/efeito externo.

## Execuções verificadas

- [48 testes](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/47304646619): recepção 32 KiB, duplicata exata versus colisão, abertura 59 min, vencimento 61 min.
- [51 testes](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/47304948687): fila persistente, recuperação de capacidade, diário de avisos, trava da drenagem.
- [82 testes](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/47305667210): commit 5763927af128bc5762ccd9c3c652e2883eb4099e, oito workflows aprovados, 100% cobertura do módulo de migração (não de todo o projeto).
- [84 testes](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/47306498628): commit bda07689f89fed43e9f91de8ca6344238b47bd89, 1 warning, 8 subtests, zero skips. Reconciliação PostgreSQL com histórico nativo.
  - V8_CROSS_LOCK connections=30 create=15 cancel=15 acquired=1
  - V8_CALENDAR_TIMEOUT readback_404=held readback_200=confirmed writes=1
  - V8_RECONCILIATION_PG 200=BOOKED native_origin=verified provider_POST=0
  - V8_RECONCILIATION_PG 404=HOLD claim=preserved provider_POST=0

## Decisões e pendências

- O ID Google determinístico é persistido na configuração da epoch antes de efeitos externos. HTTP 409 exige readback com correspondência exata. A rotina no worker usa GET, com autorização e trava de calendário; a confirmação reconciliada preserva o histórico nativo.
- HTTP 404 após timeout ambíguo não prova ausência definitiva; mantém HOLD, sem novo POST nem liberação indevida. Liberação automática mediante prova conclusiva de ausência ainda não implementada.
- O ensaio 30 conexões prova contenção na trava compartilhada CREATE/CANCEL; não é execução simultânea integral de ambos os fluxos externos.
- Recepção: limite 32768 bytes, sem truncar corpo assinado. Recibo transacional por ID de evento e SHA256 do corpo, receptor INSERT-only. Não equivale a deduplicação semântica global de todos os fluxos.
- Fila inicial com janela 60 min, capacidade persistente, retentativa, DLQ para expirados/recusados, aviso com tentativa registrada antes do envio. Meta real não testada. Retenção/arquivamento automático, recuperação de CAPPED históricos e política completa de DLQ ainda pendentes.
- O gate nativo congelado falhou na inspeção quando os dois testes adicionais foram colocados na classe congelada (run 47306498567); os casos novos foram separados em tests/test_v8_reconciliation_pg.py e o inventário original restaurado. Revalidação do novo HEAD deve ser verificada antes de merge.
- Proteção administrativa da branch, E2E real WhatsApp/Google/Render e liberação comercial ainda não comprovados.
