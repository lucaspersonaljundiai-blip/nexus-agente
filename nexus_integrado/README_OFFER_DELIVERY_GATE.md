# Assistente NEXUS — Revalidação integral da enquete antes do envio

**Etapa técnica: 20/10/2026 — demonstração estritamente local e fictícia.**

## Problema corrigido

Cada enquete pode oferecer vários horários. Até esta alteração, a fila de
cascata confirmava que **a vaga que originou a oferta** ainda estava disponível,
mas uma **opção alternativa** da mesma enquete podia ter sido ocupada no Google
após a criação da oferta. O repasse para uma futura transportadora podia então
incluir um botão desatualizado.

## Regra nova (falha fechada)

A cada ciclo de reconciliação, depois da leitura da fonte de agenda injetada,
o NEXUS verifica que **TODOS os IDs da enquete** ainda pertencem ao conjunto
de horários permitidos para aquele paciente. A verificação usa as regras de
serviço, profissional, horário, consentimento, preferência, cadastro de vagas,
agenda externa e reservas locais. Também preserva as verificações anteriores:
identidade do agendamento original, fotografias de vaga, validade temporal,
correspondência do trabalho da cascata e validade do profissional.

Se ao menos uma opção ficar indisponível, a enquete inteira é marcada `stale`
(obsoleta) e não pode passar da fila para a etapa de envio. Se a retirada já
aconteceu, a confirmação do repasse também será recusada após uma nova leitura.
A vaga livre volta à fila para recomposição com opções atualizadas e um candidato
elegível. **Não se tenta excluir silenciosamente um único botão de uma enquete
já emitida** — isso mudaria seu significado sem atualizar a mensagem.

Se a leitura externa falhar, estiver expirada, não tiver cobertura ou tiver escopo
incorreto, a operação aborta e a transação local é revertida; nenhuma oferta é
marcada como entregue. O serviço `SchedulingService` segue o mesmo caminho no
`/api/outbox_claim` e `/api/outbox_ack` da API local autenticada.

## Rodar a demonstração e todos os testes

```bash
cd nexus_integrado
python demo_offer_delivery_gate.py
python run_tests.py
```

A demonstração simula uma enquete com `dia-1` e `alternativo`, a ocupação manual
de `alternativo` e a tentativa de preparar o repasse. A primeira enquete não é
entregue. Uma oferta posterior é gerada com apenas `dia-1` e passa no teste de
repasse simulado. O arquivo `tests/test_offer_delivery_gate.py` cobre também
reinicialização, recusa após lease, API HTTP, erro de leitura, permissões e
alterações de preferência.

## Limites para produção

- Não há OAuth ativo, WhatsApp, eventos reais ou notificação enviada. `handoff`
  é apenas uma marcação no SQLite de testes.
- Uma leitura sem conflito **não reserva o horário no Google**. Outro operador
  pode alterá-lo imediatamente após a leitura. A confirmação real exige nova
  conferência no provedor, coordenação de escrita, recuperação e revisão humana.
- Não é possível recolher uma mensagem já entregue quando a agenda muda.
  Ofertas clicadas devem ser novamente validadas, com resposta clara ao paciente
  em caso de indisponibilidade.
- O software existente permanece desabilitado para agendamento em produção e
  precisa de implantação segura, integração da API oficial e revisão LGPD.
