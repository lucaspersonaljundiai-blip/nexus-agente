# NEXUS — entrega incremental do motor de cascata (20/10/2026)

## Resultado

O código existente do pacote `Assistente_NEXUS_Work_Integrado.zip` foi usado como base, sem reescrever o produto do zero.

**Suítes executadas após mudanças:**

- Histórica: **231 testes**, resultado **OK**.
- Atual (incluindo os novos módulos): **521 testes**, resultado **OK**.
- **Total: 752 testes automatizados aprovados.**
- Sintaxe JS verificada com `node --check`.
- Demonstração SQLite repetida: **1 cancelamento, 2 antecipações, 1 novo encaixe, 3 agendamentos ativos**.
- Testes de escala com cadeias de **1, 2, 5, 10, 20 e 30 vagas**, sem duplicação de pacientes ou horários.
- Interface verificada em Chromium headless com viewport móvel (390×844) e chamadas do JS encaminhadas por uma ponte de teste à API HTTP local real. Fluxo: login → escolher horário → voltar → escolher dia → selecionar data → horário → confirmar. A navegação direta do Chromium para localhost estava bloqueada por restrição do ambiente, portanto **não** foi validado o transporte direto Chromium-HTTP nem Android real.

## Mudanças significativas

1. Fila transacional de oportunidades de vaga com eventos idempotentes e separação por clínica.
2. Cancelamento confirmado reabre vaga apenas depois de uma ação autorizada do operador.
3. Antecipação gera automaticamente a próxima vaga na fila; candidato compatível recebe **oferta preparada**, não mensagem.
4. Recusas/expirações procuram próximo candidato, com controle de tentativas e prevenção de duplicação do mesmo menu.
5. Confirmação via API autentica origem e usuário, verifica opção originalmente oferecida, reconsulta regras da agenda local e trata repetição de aceite.
6. Fluxo de pacientes escolhe preferência de dia ou horário por botões reais, sem precisar digitar.
7. Auditoria histórica preservada e contagem de *encaixes novos* separada de *antecipações*.

## Onde está o código

- `nexus_adaptacao/cascade.py`: orquestração de cascata.
- `nexus_adaptacao/scheduling_service.py` e `scheduling_server.py`: API local e segurança do fluxo.
- `nexus_adaptacao/preference_polls.py` e `scheduling_ui/app.js`: menu clicável.
- `tests/test_cascade.py`, `tests/test_cascade_api.py`, `tests/test_cascade_stress.py`: cobertura adicionada.
- `demo_cascata.py`: validação reproduzível.
- `README_CASCATA.md`: instruções e limitações.

## Advertências sobre escopo

**Concluído nesta entrega:** motor **local e fictício** de cascata, persistência e API simulada.

**Não concluído:** integração real OAuth/leitura/escrita Google Agenda, webhook oficial de WhatsApp, entrega de enquetes no aplicativo, autenticação individual de pacientes reais, hospedagem online e preparação LGPD para produção. Não afirmar que o agente trabalha 24 horas ou está em produção.

Não houve push no GitHub, alterações do NÁUTILOS, contratação paga ou mensagens externas. O código não contém dados reais de pacientes.

Os testes anteriores ocasionalmente emitem avisos Python `ResourceWarning` sobre conexões legadas não fechadas e `DeprecationWarning` em `fork`. **Não houve falha de teste**, mas esses avisos merecem correção antes de endurecimento operacional.
