# SKYNET — rotina de continuidade aplicada à PR #225 (proposta operacional)

Fonte: manual fornecido pelo responsável, “SKYNET — ROTINAS DE AUTONOMIA E CONTINUIDADE”, v1.1, 06/11/2026. Este arquivo aplica o procedimento à tarefa NIA/OpenAI; **não instala supervisor, não ativa execução automática e não atesta testes externos**.

## Identificação e limites
- Tarefa: NIA-OPENAI-225; objetivo: adaptador opcional de respostas de texto, sem autoridade de agenda.
- Branch: `feature/nia-openai-offline-20261107`; PR: #225; base: `engineering/local-operational-pilot-20261105`.
- Proibido: merge/deploy em produção, envio de dados de pacientes, criação de chave em repositório, gastos não controlados, confirmação de consultas pela IA.
- Orçamento aprovado para futuro teste da API: US$ 5. **Não há limitador financeiro implementado nem autorização para consumir sem controle técnico verificável.**

## Checkpoint — estado verificável
- Etapa: adaptador default-off, testes unitários e workflow CI escritos.
- Evidências: `nia_openai_adapter.py`, `test_nia_openai_adapter.py`, `.github/workflows/nia-openai-offline.yml`, `docs/NIA_OPENAI_INTEGRATION_GATES.md`.
- Último commit conhecido no momento do checkpoint: `6d96d1258b9c99688a844cf0d5f86ba66ff60c87`; consultar o GitHub antes de assumir que continua atual.
- Testes CI: não confirmados neste checkpoint. Não confundir arquivos de teste existentes com execução aprovada.
- Efeitos externos: nenhum envio ou chamada real à OpenAI comprovado.
- Operações pendentes/incertas: confirmar workflow CI e revisão; identificar contrato real de mensagens da NIA; implementar roteamento sem permitir ações de agenda; validar privacidade e orçamento.

## Inicialização de cada sessão
1. Conferir objetivo, autorização e escopo atual.
2. Ler PR #225, commits, CI e eventuais revisões; reconciliar mudanças de outros agentes.
3. Confirmar checkpoint contra SHA e artefatos atuais.
4. Executar teste mínimo reproduzível antes de modificar dependências.
5. Escolher a menor alteração testável e definir resultado esperado.

## Ciclo e recuperação
1. Registrar intenção de mudança, caminho e SHA base.
2. Fazer uma alteração reversível em branch de trabalho; testar e observar resultado.
3. Registrar evidência, commit, status de CI e próximo passo.
4. Para falha transitória: retentativas limitadas, com intervalo crescente e respeito a Retry-After.
5. Para timeout após gravação: consultar GitHub/destino antes de repetir.
6. Para permissão negada: não contornar; seguir tarefas independentes permitidas.
7. Para estado incerto: registrar como incerto, não declarar sucesso.

## Critérios de aceite
- Testes unitários e CI aprovados no SHA correspondente.
- Revisão independente de privacidade, autenticação, comportamento e custo.
- IA não tem acesso a credenciais de calendário nem permissão para efetivar agendamento.
- Roteamento de mensagens usa apenas dados sintéticos e mantém fallback humano.
- Controle de gastos implementado e validado antes da primeira chamada paga.
- Somente então avaliar ativação em ambiente de testes separado, com autorização aplicável.

## Limite de continuidade
Este documento é um checkpoint e um roteiro. Continuidade automática exige processo supervisor/agendador ativo, armazenamento durável, gatilho, STOP, métricas e teste de recuperação. Nenhum desses mecanismos é ativado por este commit.
