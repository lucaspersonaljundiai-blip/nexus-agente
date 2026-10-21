# NEXUS — Rodada 4: 10 frentes e diagnóstico de CI (21/10/2026)

**Base preservada:** ZIP de 1.503 testes da rodada 3. **Estado:** offline, sem conexão Meta ou Google real, sem pacientes ou clínicas contatados, sem faturamento. Não autorizar implantação.

## Avanços materiais

| Frente | Entrega feita agora | Ainda pendente para operação |
|---|---|---|
| 1. Agenda | `calendar_source_gate.py` recusa origem/agenda/tenant/escopo revogado, snapshots dessincronizados | OAuth real por clínica; revalidação no Google antes de confirmar |
| 2. Integrações | contrato de proveniência distingue mock e atestado de Google, nunca presume API conectada | webhooks publicados, credenciais oficiais, confirmação E2E |
| 3. Segurança e LGPD | `clinic_access.py` bloqueia role/tenant/sessão/pausa; briefing mantém estrita whitelist | autenticação real e política documentada de retenção/DSAR |
| 4. Cobrança | `billing_close.py` prévia mensal bloqueada por disputa, mês incompleto, conflito de recibos ou orçamento | contratos, cobrança real, reconciliação externa com prova autenticada |
| 5. Captação | `founder_offer.py` exige permissão de contato empresarial; não envia mensagem | aquisição por fontes legais, consentimento confirmado, CAC medido |
| 6. Atendimento | simulação compõe preferência por dia, lista clicável, token HMAC e verificação posterior | botões reais e segundo clique explícito em transação protegida |
| 7. Painel | `guarded_dashboard` verifica isolamento de clínica e suprime coortes pequenas | autorização do servidor e UI autenticada |
| 8. Testes | 49 testes novos e correção de teste intermitente em assinatura alterada; total local 1.552 | verificar CI remoto após sincronizar branch |
| 9. Comercial | 30 dias de observação e desconto de 50% **na base** das três primeiras mensalidades, exclusivamente em simulação para até 3 fundadores | validar custos e disposição a pagar; nenhuma oferta contratual aprovada |
| 10. Escala | verificação de isolamento nos pontos de entrada do painel e agenda; mês por clínica | concorrência real multi-worker e banco transacional de produção |

## Diagnóstico da falha GitHub Actions da rodada 3

Em 21/10, run `39542082761` / PR #7: **1.503 testes descobertos; grupo `current_2` falhou; outros cinco grupos passaram.** O runner antigo só imprimia resumo, não a falha. Identificado e reproduzido localmente um teste intermitente em `tests/test_whatsapp_replies.py`: `sig[:-1]+'f'` não altera a assinatura se ela terminar em `f`. Substituído por flip condicional garantido; esta causa é **plausível**, mas o log GitHub antigo não detalhava a exceção, então não é prova da causa específica do CI remoto.

O runner atualizado mostra o trecho da exceção quando uma suíte falha. Regressão completa local após a correção: **1.552 testes OK (1.321 atuais + 231 históricos)**. Falhas antigas de `ResourceWarning` em SQLite ainda aparecem e devem ser corrigidas separadamente. Nenhum resultado local comprova CI verde.

## Política operacional

- Os modelos que recebem `read_scope_attested` ou `authenticated_upstream` confiam na afirmação de um servidor; não criam OAuth nem validam tokens oficiais sozinhos.
- A seleção da vaga não confirma agendamento. É necessário verificar novamente a agenda e obter o segundo clique antes de uma operação real.
- Apenas pacientes únicos com atendimento por mensagem de serviço autenticada e entregue podem ser faturáveis, pela política; recibos isolados Meta não bastam.
- A prévia de cobrança nunca emite cobrança, o painel não inclui histórico clínico, a demonstração não envia mensagem e os preços são apenas hipóteses.
- Os nove portões de produção da rodada 3 continuam sem comprovação externa.
