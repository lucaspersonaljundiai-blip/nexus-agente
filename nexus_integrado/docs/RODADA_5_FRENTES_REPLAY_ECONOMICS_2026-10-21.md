# NEXUS — Cinco frentes, rodada de continuidade: segurança de respostas e cenários comerciais

**Data:** 21/10/2026. **Base:** PR #10 com 1.642 testes GitHub aprovados. **Mudança:** branch de revisão isolada, sem merge automático. **Ambiente:** dados inteiramente fictícios, sem chamadas Meta/Google.

## Cinco frentes trabalhadas

**1 — Segurança.** Novo módulo `nexus_adaptacao/demo_menu_reply_ledger.py`. O SQLite registra de forma transacional uma única resposta distinta por token de enquete e clínica, com chave HMAC própria para digests. Um clique idêntico repetido é identificado como duplicado; a troca posterior por resposta diferente é bloqueada. Testes cobrem corrida entre trabalhadores locais, reinício do processo, clínica cruzada, token expirado e adulteração. O banco não contém token, telefone, conteúdo de mensagem, referência de contato, dados clínicos ou resposta em texto claro.

**2 — Atendimento/agenda.** `interactive_menu_context.py` passa a incluir nonce criptograficamente aleatório por emissão de enquete (token interno v2). Dois menus iguais, criados no mesmo instante para o mesmo contato fictício, geram tokens distintos. Primeira escolha e navegação continuam **sem confirmação de consulta**; clicar duas vezes não reserva horário nem dispara envio.

**3 — Integrações.** Ledger fica restrito a uma base SQLite local de demonstração; é uma prova de idempotência local, **não** webhook oficial Meta, mensageria, autenticação externa, defesa de replay distribuído ou atomicidade com Google. A verificação de token ocorre antes de qualquer mutação no banco. Permanecem bloqueadas credenciais, hospedagem e nove gates de produção.

**4 — Cobrança.** `five_fronts_preflight.py` agora recalcula o cenário financeiro normal diretamente do plano selecionado, volume e parâmetros também usados no teste de estresse. Se o orçamento informado tiver preço, imposto, custo, margem ou mensagens divergentes, bloqueia a recomendação com `financial_assumptions_mismatch`. Cobrança por clínica e por pacientes únicos atendidos continua apenas hipótese; jamais por letra, mensagem ou profissional.

**5 — Captação.** O funil comercial de preflight não recomenda repetição de demonstração para clínicas com piloto já concluído (`pilot_completed`); a próxima ação deve ser análise comercial ou contratação, não uma nova oferta automática. Continuam obrigatórios opt-in empresarial e diagnóstico.

## Verificação

Novo `tests/test_menu_reply_ledger_and_economics.py`: **28 testes novos** para idempotência/concorrência, validação negativa, privacidade, reconciliação financeira e regras B2B. Espera-se 1.670 testes no total se a suite completa passar, mas **não afirmar resultado antes do CI**.

Testes dirigidos: `cd nexus_integrado && python -m unittest discover -s tests -p test_menu_reply_ledger_and_economics.py -v`. Regressão: executar `scripts/run_test_shards.py` no GitHub Actions.

## Limites e próximos impedimentos

- Uma única resposta distinta por token no SQLite **não é garantia de entrega única** entre Google, Meta e vários serviços. Produção exige coordenação distribuída, idempotência por evento, autenticação real, registro durável de resultados externos e recuperação após falhas.
- `nonce` gera tokens novos a cada emissão, não prova que uma mensagem foi enviada. Segurança exige guardas de autorização por clínica e revogação/expiração.
- O orçamento recalculado segue usando custos **supostos**, não contratos ou preços reais de WhatsApp, IA, hospedagem e tributação.
- A demonstração no Render (PR #8) segue impedida sem acesso ao GitHub privado no provedor; nenhum serviço foi implantado nesta rodada.
- **Não usar pacientes reais, não enviar mensagens, não faturar, não mesclar automaticamente, não tocar NÁUTILOS**.
