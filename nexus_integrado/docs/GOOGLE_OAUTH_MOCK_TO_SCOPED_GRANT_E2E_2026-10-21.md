# NEXUS — consentimento OAuth fictício até disponibilidade (sem rede)

**Data:** 21/10/2026. PR #26 `chat/nexus-six-fronts-20261021`. Ambiente **exclusivamente offline e fictício**.

## Implementado e verificado

- `nexus_adaptacao/google_oauth_mock_activation.py`: conecta, em simulação, o estado de consentimento Google OAuth (uso único e PKCE), a resposta de um **SDK fictício** e o `ClinicGoogleReadGrant` já existente, limitado à clínica, calendário, profissional e unidade. **Não usa biblioteca cliente Google, chave, client secret, autenticação real, rede ou tokens válidos.**
- `MockGoogleSDKReceipt`: exige token de formato `mock.google.access.<32 hex>`, código `mock.google.code.<32 hex>`, escopo exclusivamente `calendar.events.readonly`, token Bearer de teste, audiência igual ao `client_id` da simulação, sujeito *fictício* esperado e tempo válido. Tokens, códigos e segredos não aparecem em `repr`, resposta de aplicação, banco SQLite ou log.
- Se o usuário simulado negar consentimento, o estado OAuth é consumido e não pode ser reusado. Se o suposto SDK devolver audiência/identidade/escopo inválidos, a autorização também é consumida sem ativar leitura. Código com formato de OAuth real é expressamente recusado pelo módulo de simulação.
- `MockGoogleActivationResult.google_connected=False`, `provider_identity_verified=False`, `token_exchange_performed=False` e `simulation_only=True`, mesmo em caso de sucesso. O `test_grant` só deve ser empregado com `refresh_scoped_google_fixtures` e `page_loader` injetado localmente.
- `tests/test_google_oauth_mock_activation.py` adiciona 20 testes que exercitam CSRF/state, PKCE, consentimento recusado, fraude entre clínicas, escopo de escrita, token real acidental, resposta falsa ou expirada, conservação de segredos e caminho completo até remover da oferta um horário ocupado fictício sem criar reserva.
- CI **verificado** para commit `8bc0aa1937a1567f6b4a57b72a6bc2870b8d8d01`: **2.773 testes aprovados em 104 módulos**, https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39659937724.

## A integração verdadeira permanece bloqueada

Mesmo com a simulação E2E funcionando, **não existe conexão OAuth Google ativa no servidor NEXUS**. O fluxo para operação real requer:

1. Cliente OAuth **Web** criado pelo proprietário no Google Cloud com redirect HTTPS previamente registrado, domínio sob controle do NEXUS, tela de consentimento apropriada, conta/usuários de teste e consentimento autenticado.
2. SDK oficial executando troca de `authorization code` por tokens no backend privado com `state`, PKCE, identidade e permissões efetivamente verificadas. O campo `google_subject_fixture` deste exercício NÃO verifica uma identidade Google verdadeira. Para autenticar identidade, projetar mecanismo apropriado com o provedor e os escopos adicionais necessários, respeitando minimização de dados.
3. Guardar credenciais por clínica em cofre/KMS, acesso mínimo e revogação, auditoria, monitoramento e LGPD. Não expor dados reais ou tokens na demo, GitHub, chats, logs ou screenshots.
4. Aplicar allowlist em **cada** GET para clínica, calendário, profissional e unidade. O escopo `calendar.events.readonly` cobre eventos de todas as agendas acessíveis à conta, não limita a um calendário por si só. Fonte: https://developers.google.com/workspace/calendar/api/auth
5. Como primeira etapa real, **somente leitura** do calendário separado `NEXUS — TESTES`, preferencialmente com uma identidade dedicada sem acesso à agenda pessoal. Ausência de eventos não cria vagas. Nenhum agendamento real é autorizado por esta entrega.
6. Para escrita futura, autorização separada, proteção de concorrência e reconciliação de eventos, operação de confirmação supervisionada e testes de restauração de backup.
7. WhatsApp Meta continua sem endpoint de paciente real; Claude permanece totalmente desligado. **Avisar, estimar e pedir aprovação antes de qualquer chamada que possa gastar créditos do Claude.**

## Regras fixas preservadas

- Produto atende várias especialidades, não apenas odontologia.
- Profissional recebe briefing **só de três itens**: motivo da consulta; primeira ou retorno; exames existentes e quais. Cadastros, observações, histórico e contatos ficam em abas separadas.
- Paciente escolhe dia ou horário por opções de clique após checagem da agenda; seleção não é confirmação até segunda validação.
- Cliente paga **por clínica** e faixa de pacientes únicos atendidos, mais excedente, não por mensagem/token/profissional.

**Nenhum crédito pago ou Meta usado, nenhuma consulta real acessada, nenhum agendamento alterado, nenhum deploy Render efetuado.** PR #26 deve permanecer offline/draft até auditoria e configuração humana.
