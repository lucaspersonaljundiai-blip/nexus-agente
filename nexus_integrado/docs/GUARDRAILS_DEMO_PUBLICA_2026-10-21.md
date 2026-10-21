# Assistente NEXUS — Blindagem da demonstração web fictícia
Data: 21/10/2026 · Continuidade do PR #15 · **Não é produção**

## Objetivo
Impedir que a publicação de uma demonstração comercial exponha dados de pacientes ou dê a entender que o WhatsApp e o Google Agenda já estão ligados, mesmo por engano em uma atualização do arquivo de exemplo. O demonstrador continua uma aplicação WSGI estática, separada do motor real.

## Mudanças desta rodada

- O adaptador de hospedagem `hosted_demo.py` agora chama `validate_fictional_fixture` **antes de expor qualquer endpoint**. Campos extras na raiz ou na agenda são proibidos — inclusive nomes, contato, exames, IDs reais e credenciais que alguém acrescente inadvertidamente.
- IDs fictícios de clínica e horário são fixos (`clinicA` e `slotA`). A origem deve ser `offline_mock`, com `verified_by_google_here=false`, `booking_performed=false`, segundo clique não realizado e contadores de mensagens, pacientes, chamadas externas e cobranças todos exatamente zero.
- O briefing técnico permanece limitado a **três informações**: motivo da consulta; primeira consulta ou retorno; se há exames e quais. Não é permitido incluir cadastro ou histórico no arquivo de demonstração.
- `/api/overview` mostra somente um resumo inventado das **cinco frentes**, com todos os indicadores de produção e integração reais bloqueados. `/` apresenta as cinco frentes em texto. Nenhuma opção cria consulta, paciente, lead, cobrança ou mensagem.
- HTTP mantém GET/HEAD sem estado, POST e outros métodos em 405, sem CORS permissivo, com cache desativado, CSP restrita e não indexação.

## Testes

`tests/test_hosted_demo_contract.py` acrescenta **34 casos** que tentam introduzir dados confidenciais na fixture, modificar flags, fingir integração real, incluir briefing administrativo e abrir endpoints de escrita. Também testam o resumo estático, a política de cabeçalhos, a ausência de eco do corpo HTTP e a preservação de dados fictícios.

Comando direcionado (somente local):
`cd nexus_integrado && python -m unittest discover -s tests -p test_hosted_demo_contract.py -v`

A suíte integrada do PR #15 possuía **1.750 testes aprovados**. Apenas o resultado remoto do último commit poderá confirmar a contagem após estes 34 testes.

## Controle de implantação

**Work/Render somente após revisão e workspace explicitamente escolhido:** autorizar GitHub App Render para o repositório privado `nexus-agente` e apontar, em um serviço de teste manual e gratuito, exclusivamente para `nexus_integrado/hosted_demo.py`. Verificar `/healthz`, `/api/overview`, `/api/demo`, POST=405, ausência de e-mails, telefones, nomes reais, tokens e cobranças. Não apontar a internet para outro servidor do repositório.

O conector Render exige confirmação do workspace antes de operações de serviço. Uma lista de workspaces não significa autorização para selecionar automaticamente o ambiente. **Nenhum serviço foi criado.**

Para pilotos reais continuam pendentes: autenticação/MFA do operador; WhatsApp Meta oficial e opt-in; OAuth Google por clínica; confirmação transacional de agenda; banco multi-tenant de produção e backup-restauração; LGPD; observabilidade, pausa e resposta a incidentes; revisão e aprovação dos nove gates. A aprovação offline da fixture não satisfaz qualquer gate.

NÁUTILOS não é parte desta entrega. Sem pacientes reais, mensagens, cobrança ou alteração da main.
