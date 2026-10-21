# NEXUS — cinco frentes, rodada de pré-piloto fictício (21/10/2026)

**Origem:** branch `feature/5-frentes-coordenadas-20261021` (PR #9), com 1.607 testes aprovados anteriormente. Alterações desta rodada em branch separada; não há merge, deploy nem atendimento de pacientes reais.

## Entregas concretas

1. **Segurança e isolamento:** novo contrato `interactive_menu_context.py` assina, com HMAC-SHA256 e expiração, um contexto de menu gerado pelo servidor, vinculado à clínica e à referência de contato. Mudanças de rótulos visíveis, opções, página ou navegação invalidam a assinatura. A identidade de contato não aparece no token em texto claro. A validação nunca confirma agendamento e NÃO fornece proteção de replay de uso único sem estado durável.
2. **Atendimento/agenda:** respostas por enquete continuam em dois passos; navegação é exclusivamente `refresh_menu`, seleção continua `select_only`, e resposta fora da página é recusada. A regra só valida um menu fictício construído no backend, e não prova entrega via WhatsApp ou a disponibilidade atual do Google Agenda.
3. **Integrações:** um preflight sem transporte recusa alegar OAuth Google pela mera presença de um objeto com `provider='google'`. O checklist real de nove gates permanece **0/9**, sem evidência externa verificada. A hospedagem Render do PR #8 continua bloqueada pelo acesso próprio ao repositório privado.
4. **Cobrança:** a função `assess_five_fronts_pilot_preflight` integra o orçamento validado da clínica a uma simulação de custo normal e estresse, impedindo recomendação de demonstração quando todas as faixas são financeiramente inviáveis. Nenhuma cobrança por profissional, mensagem ou letra ao cliente. Nenhum preço definitivo ou tarifa oficial é afirmado.
5. **Captação:** o mesmo preflight exige estágio comercial coerente, permissão de contato empresarial, diagnóstico e prontidão. Um lead ainda `identified` não salta diretamente para a indicação de demonstração por ter flags antigas marcadas; clientes desqualificados/contratados também são bloqueados. Nenhum contato é disparado.

## Testes novos

`tests/test_five_fronts_preflight.py` contém **35 testes** (22 de menu e 13 de preflight): adulteração de assinatura, rótulo, página, clínica e contato; prazo vencido; seleção fora da página; ausência de opt-in; estágio prematuro; orçamento inviável; clínica cruzada; falsa fonte Google e nenhum efeito real.

Regressão local prioritária: `cd nexus_integrado && python -m unittest discover -s tests -p test_five_fronts_preflight.py -v`.
CI remoto: usar `.github/workflows/nexus-pr-regression.yml` para validar o commit atual. A contagem só é atualizada após o CI passar.

## Limites de segurança fundamentais

- Token HMAC é **contexto de validação do menu do servidor**, não token a enviar como `reply.id` do WhatsApp, nem credencial de paciente. Expiração não garante uso único; o servidor de produção precisa de identidade, armazenamento, idempotência e revogação.
- Apenas o servidor autorizado poderá afirmar leitura nova diretamente do Google; os snapshots atuais são passados pelo chamador e não são prova de integração.
- Qualificar uma demonstração fictícia não autoriza uso com pacientes reais, publicação, custos ou contato comercial. Manter os nove gates, auditoria independente, autorização humana e LGPD.
- NÁUTILOS não foi alterado.
