# NEXUS — retorno Google OAuth, verificação de segurança e bloqueios reais

**Data:** 21/10/2026. **Destino:** PR #26, branch `chat/nexus-six-fronts-20261021`, sem deploy público.

## Resultado entregue

- `nexus_adaptacao/google_oauth_callback_offline.py`: parser estrito de callback **simulado** OAuth para aplicações web. Recusa campos repetidos (inclusive `state`, `code` e `scope`), campos desconhecidos, URL absoluta ou fragmentada no lugar da query, sequências percent inválidas, códigos malformados, combinação `code + error`, tentativa de elevar o escopo de leitura e tokens de estado incorretos.
- `consume_google_callback_offline`: compara o estado recebido com o estado da **sessão confiável do backend**, exige prova PKCE obtida pelo servidor e chama o pré-consentimento existente com consumo de estado único e transacional. Se Google recusa, o estado também é consumido; não se habilita API.
- Objetos simulados nunca mostram `code`, `state` ou `pkce_verifier` em `repr`. O retorno não confirma usuário Google, não fornece autorização real, não persiste código/token e nunca realiza operação remota, leitura ou escrita no Google.
- `tests/test_google_oauth_callback_offline.py` adiciona 21 testes para confusão de parâmetros, alteração de clínica ou calendário, replay após reinício, concorrência, erros do provedor, expiração, retorno mínimo, estado, alcance do escopo e ausência de dados privados no SQLite.
- **CI verificado:** commit `98b02128d2a953c47289e36e384e0445841cb114`: **2.736 testes aprovados em 102 módulos**. https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39656769488

## O que ainda NÃO está conectado

A conexão oficial Google deve ser feita em ambiente privado por aplicativo OAuth próprio sob uma conta com autorização expressa. O conector de Google Calendar do ChatGPT não fornece automaticamente credenciais ao servidor NEXUS. Antes de qualquer agendamento real:

1. Criar o cliente OAuth Web no Google Cloud (avaliar termos/verificação do aplicativo). Registrar uma URI de retorno HTTPS exata no backend privado de testes, não na demo pública.
2. Concluir consentimento real de conta permitida e validar `state`, PKCE, code exchange oficial, conta autenticada e escopos realmente concedidos pela biblioteca suportada do Google. O bool `code_received=True` do protótipo **não é verificação do Google**.
3. Guardar tokens de refresh/acesso em cofre, com revogação, rotação, tempo de vida, MFA, auditoria e isolamento de clínicas; segredos jamais em GitHub/chat/logs.
4. Permitir estritamente o escopo `https://www.googleapis.com/auth/calendar.events.readonly` quando só leitura for necessária. O Google descreve esse escopo como leitura de eventos **em todas as agendas acessíveis à conta**; o backend NEXUS deve verificar a allowlist de agenda+profissional+unidade em **toda leitura**. Favor testar com uma conta dedicada à agenda secundária NEXUS — TESTES, sem exposição de agenda pessoal.
5. A disponibilidade não depende apenas de eventos ocupados: precisa considerar escala, capacidade, tipo/duração do serviço, bloqueios, antecedência e autorização do profissional. Nenhuma opção oferecida equivale à confirmação; consultar novamente antes de qualquer reserva.
6. Isolar homologação e piloto real, comprovar LGPD, backups e incidentes; manter bloqueado para pacientes reais até os 9 gates técnicos + autorização humana.

**Documentação oficial verificada:** https://developers.google.com/identity/protocols/oauth2/web-server e https://developers.google.com/workspace/calendar/api/auth

## Política inalterada

Assistente NEXUS para Clínicas de Atendimento Especializado; uma assinatura por clínica, planos por pacientes únicos atendidos. Briefing exibido ao profissional somente **motivo da consulta; primeira/retorno; exames e quais**. WhatsApp/Claude seguem desligados em produção. **Avisar e pedir autorização antes de qualquer uso que possa gastar créditos pagos do Claude.**

**Nenhum crédito Claude foi consumido, nenhuma agenda foi alterada, nenhum paciente real foi acessado e nenhum deploy Render foi realizado nesta rodada.**
