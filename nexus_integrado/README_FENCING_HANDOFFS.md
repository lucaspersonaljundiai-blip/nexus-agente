# NEXUS — Tratamento conservador de envios interrompidos

**Entrega local de 20/10/2026. Somente simulação com dados fictícios.**

## Alterações

1. Uma transição de clínica de `running` para `paused` troca, **na mesma transação SQLite**, todas as ofertas de mensagem `leased` daquela clínica para `review_required`. Apaga-se o token de autorização da oferta e seu vencimento. Isso bloqueia ACKs e reutilizações do token antigos depois de uma retomada.
2. Propostas ainda `queued` são preservadas; a fila só voltará a tentar uma entrega quando a clínica estiver reativada e o motor reconferir a validade de sua oferta.
3. As propostas com `review_required` não são reenviadas automaticamente mesmo que seu lease expire ou o processo seja reiniciado. O sistema não sabe se uma mensagem já chegou ao provedor.
4. Um administrador pode usar `safety_held_handoffs` para consultar referências técnicas das propostas em revisão. Nenhum nome, telefone ou conteúdo clínico aparece nessa resposta. O comando `safety_discard_handoff` permite concluir a revisão descartando a tentativa local de envio, de forma idempotente, com `review_acknowledged: true`. **Descartar a tentativa não comprova que o provedor externo não enviou a mensagem**, não cancela consultas nem autoriza uma nova tentativa.
5. `outbox_preflight` confirma que uma autorização *está válida naquele instante* antes de uma tentativa de envio: clínica ativa, token correto, lease válido, oferta preparada e consentimento ainda ativo. Um worker real deverá executar essa rechecagem imediatamente antes de acionar o transporte.
6. A verificação de integridade foi atualizada para reconhecer os estados `review_required` e `discarded_after_pause`, mas assinala erro se um deles continuar com token ou lease.

## Comandos de serviço

```python
service.execute(admin, 'safety_held_handoffs', {}, now=now)
service.execute(admin, 'safety_discard_handoff', {
    'offer_id': 'IDENTIFICADOR_OBTIDO_NA_REVISAO',
    'review_acknowledged': True,
}, now=now)
service.execute(operator, 'outbox_preflight', {
    'offer_id': 'IDENTIFICADOR_DA_PROPOSTA',
    'claim_token': 'TOKEN_DO_LEASE',
}, now=now)
```

As três ações também estão disponíveis pelas respectivas rotas HTTP **localhost** `/api/safety_held_handoffs`, `/api/safety_discard_handoff` e `/api/outbox_preflight`, usando o controle de papéis local existente. Esses tokens são dados internos sensíveis à operação e não devem aparecer no WhatsApp nem ser expostos em logs.

## Reproduzir

```bash
python demo_pause_handoff_fencing.py
python -m unittest discover -s tests -p 'test_pause_handoff_fencing.py' -v
python run_tests_partitioned.py
```

A suíte completa desta entrega foi executada em grupos: **231 históricos + 340 + 197 + 181 + 243 atuais = 1.192 testes aprovados.** Os 23 testes novos estão em `tests/test_pause_handoff_fencing.py`.

## Limite crítico

**Não é fencing distribuído nem garantia de exatamente uma mensagem.** O cancelamento de tokens acontece no banco local, mas uma chamada ao provedor que já tenha iniciado antes da pausa pode chegar ao destinatário. Existe janela entre a preflight e o envio externo. Para produção são necessários workers distribuídos cooperando com versão/epoch e idempotência do provedor, reconciliação de entrega, revisão de incidentes, credenciais por clínica, infraestrutura segura, conformidade LGPD e testes de falha end-to-end. Neste protótipo, nenhuma mensagem ou alteração de agenda real foi realizada.

**Escopo NEXUS somente. O NÁUTILOS não foi alterado.**
