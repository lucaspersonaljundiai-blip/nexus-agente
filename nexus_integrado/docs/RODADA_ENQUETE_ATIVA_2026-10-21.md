# NEXUS — rodada de atualização de enquetes, cinco frentes

**Data:** 21/10/2026. Base: PR #11 com 1.670 testes aprovados. Os novos arquivos continuam em ambiente inteiramente offline, com dados fictícios. Não há publicação ou uso com pacientes reais.

## Entrega da rodada

- **Segurança:** `DemoMenuReplyLedger` passa a expor um segundo caminho, `activate_demo_menu` e `receive_active_demo_reply`, que registra a geração ativa por par clínica/contato com HMAC, permitindo apenas a enquete mais recente. Tokens previamente ativados que foram substituídos não podem ser reativados, inclusive após reiniciar o programa. Transação `BEGIN IMMEDIATE` evita que clique e substituição tenham decisões inconsistentes no mesmo arquivo SQLite.
- **Atendimento/agenda:** a resposta de uma enquete anterior fica inválida se o NEXUS apresentar outra para aquele contato. Enquetes do mesmo instante já possuem nonce distinto. Navegar continua não marcando consulta; clique de escolha exige confirmação separada e verificação de disponibilidade em agenda REAL antes de gravação.
- **Integrações:** assinatura HMAC, validação da resposta e registro ficam no backend de simulação, sem Meta/Google. Métodos novos verificam a enquete ativa antes de registrar escolha; não comprovam mensagem enviada ou calendário consultado. Não usar o método legado `receive_demo_reply` quando a política de enquete ativa for exigida. Nenhuma garantia de persistência fora de um único SQLite.
- **Cobrança:** nenhuma resposta de enquete é considerada paciente atendido, não há evento de faturamento. Os 1.670 testes anteriores de custo/margem e cobrança por clínica continuam preservados.
- **Captação:** não se enviam leads nem convites automáticos. O piloto comercial continua dependente de consentimento B2B, diagnóstico e verificação financeira, sem alterar o funil anterior.

## Validação

Novo `tests/test_menu_supersession.py` com **21 testes**: duplicidade, expiração, navegação, clínica/contato diferentes, conflito de resposta, troca de enquete, tentativas de reativação, reinício, corrida local, privacidade no SQLite e ausência de criação de agenda/cobrança. Esperado **1.691 testes** se CI passar; não afirmar antes da execução.

## Limites deliberados

- O registro de menus ativos é política estrita **local**. Sem identidade autenticada de paciente, provedor Meta, serviço distribuído, sincronização com Google e banco de produção não há liberação real.
- A transação SQLite não garante resultado exatamente uma vez quando existe um serviço externo. Caso haja uma falha de comunicação, exigir reconciliação, sinalização de resultado incerto e ação humana.
- A proteção só se aplica às novas rotas `activate_demo_menu` e `receive_active_demo_reply`. O caminho legado permanece para os testes offline antigos, **não** deve ser usado por futuros endpoints reais.
- Não realizar deploy, usar dados de pacientes, emitir cobrança, criar evento ou alterar o NÁUTILOS.
