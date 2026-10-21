# NEXUS — integração OAuth Web Google com SDK oficial (bloqueada por padrão)

Data: 21/10/2026. Branch `chat/nexus-six-fronts-20261021` / PR #26. **Sem consentimento ou conta real conectada.**

## Avanço concreto

O módulo `nexus_adaptacao/google_oauth_official_exchange.py` é um adaptador **capaz de usar** a biblioteca oficial do Google `google-auth-oauthlib==1.5.0`, mediante as condições de ativação descritas abaixo. Não se limita a emitir credenciais fictícias; contém a chamada de troca de código `Flow.fetch_token(code=...)`, mas essa chamada **não foi feita** nesta entrega.

- O intercâmbio está **desligado por padrão**, exigindo `trusted_operator_approved=True` e `live_exchange_explicitly_enabled=True` de um backend confiável. **Esses booleanos não autenticam ninguém**; precisam ser alimentados exclusivamente por uma camada de login e aprovação verificável.
- Usa `GoogleOAuthReadOnlyPreflight` para verificar estado CSRF, PKCE guardado na sessão do servidor, clínica, calendário permitido, `client_id` e URI HTTPS de retorno exata.
- O estado de autorização é consumido em transação **ANTES** de qualquer intercâmbio externo. Falha ou resultado desconhecido exige reiniciar o consentimento, sem replay da chamada paga/não paga.
- Monta `Flow.from_client_config` com o segredo OAuth obtido de cofre do servidor, escopo único `https://www.googleapis.com/auth/calendar.events.readonly`, state e PKCE de servidor, endpoint oficial Google e URI de retorno exata.
- A resposta precisa conter um token Bearer válido para uso temporário, escopo de leitura exato confirmado via `granted_scopes`, `refresh_token` e vencimento confortável. Respostas incompletas, escopo de escrita, token sem refresh ou falha do SDK são bloqueadas.
- Retorno `PendingClinicGoogleTokens` contém tokens **somente em memória**, com `google_connected=False`, `google_account_verified=False`, `vault_storage_complete=False`; o `repr` sempre oculta os segredos.
- **Nunca transforma sozinho** os tokens em concessão ativa de agenda. Falta autenticação da conta que consentiu, associação a clínica e calendário pelo operador, cofre/KMS com revogação, auditoria e política LGPD. Não publicar endpoint desse adaptador diretamente.

## Testes e evidências

- `tests/test_google_oauth_official_exchange.py`: trocas via SDK falso injetado, **zero solicitações de rede**, 17 cenários de permissão, sessão, replay, PKCE, token, escopo, vencimento, erros redigidos e segredo ausente.
- `tests/test_google_official_sdk_local_compatibility.py`: instancia a **biblioteca Google real**, mas sem `fetch_token` nem chamadas de rede. Confere endereço oficial de autorização, PKCE S256, scopes e redirect idêntico.
- `requirements-google-oauth-web.txt`: dependência **opcional**, fixa em 1.5.0. GitHub Actions instala o pacote somente para compatibilidade/testes; a demonstração pública Render não o utiliza.
- **GitHub Actions:** commit `1853439b977b531d1fc23bce06199dd5a9ffe912`, execução https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39663146259, **2.801 testes aprovados em 107 módulos**.

## Etapas HUMANAS ainda obrigatórias antes do primeiro teste conectado

1. Registrar projeto e OAuth Web Client do NEXUS no Google Cloud **sem habilitar faturamento sem autorização**; tela de consentimento e usuários de teste.
2. Separar backend HTTPS de teste da demo pública, cadastrar URI de retorno exata e manter `client_secret` e tokens **apenas no cofre privado**. Não enviar valores por chat, commit, screenshot ou email.
3. Implementar sessão do operador da clínica com autenticação forte e associar de forma verificável a conta Google que consentiu (este módulo não verifica identidade Google). Providenciar tratamento de erro, renovação/revogação, auditoria e LGPD.
4. Disponibilizar exclusivamente `NEXUS — TESTES` como agenda inicial, com identidade Google dedicada, regras de profissionais e allowlist por clínica+agenda+unidade em **toda consulta**.
5. Somente após os controles acima, autorizar no ambiente de homologação uma troca OAuth real, de cada vez e com consentimento explícito do titular. Bloquear escrita de eventos, WhatsApp real e dados clínicos até piloto supervisionado.
6. Testar retorno, leitura restrita, desconexão, reautorização e falhas de rede sem contaminar agendas pessoais ou pacientes reais.

Escopo Google `calendar.events.readonly` **não** isola uma agenda por si só: vale para eventos em **todas as agendas acessíveis à conta**. Isolamento adicional no backend é obrigatório.

Documentação oficial:
- https://developers.google.com/identity/protocols/oauth2/web-server
- https://developers.google.com/workspace/calendar/api/auth
- https://googleapis.dev/python/google-auth-oauthlib/latest/reference/google_auth_oauthlib.flow.html

## Regra comercial e custos

NEXUS continua cobrando por clínica, conforme faixa de pacientes únicos atendidos; nenhum custo é repassado por token ou mensagem individual. **Nenhum crédito do Claude consumido**, nenhum acesso Google real, nenhum evento alterado, nenhum paciente, nenhuma publicação Render. O trabalho ainda não está pronto para produção.
