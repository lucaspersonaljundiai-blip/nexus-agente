# Assistente NEXUS — Credenciais administrativas por clínica (pré-piloto)

Data: 21/10/2026. Entrega mantida na branch `release/nexus-offline-pilot-candidate-20261021`, PR #25 **draft**.

## Segurança local implementada

Até então, `AccessStore` fornecia métodos internos de configuração local `issue`, `revoke` e `list_credentials`. Eles continuam compatíveis com fixtures/scripts confiáveis, mas **não verificam um administrador autenticado e nunca devem ser diretamente expostos em rotas HTTP**.

A nova API administrativa tem quatro operações distintas:

- `issue_scoped_credential(admin_token, role, ttl_minutes, now)`: verifica uma credencial de `clinic_admin` ativa **dentro da mesma transação SQLite** que cria a nova credencial; deduz clínica da credencial do administrador; emite um token de demonstração único e atribui o papel somente dentro daquela clínica.
- `list_scoped_credentials(admin_token, now)`: limita a listagem à clínica do token. Não devolve tokens, hashes, identificadores de pacientes ou histórico.
- `revoke_scoped_credential(admin_token, credential_id, now)`: no mesmo `BEGIN IMMEDIATE`, verifica a autorização, exige vínculo da credencial alvo à clínica e revoga atômica e idempotentemente. IDs estrangeiros e inexistentes produzem a **mesma resposta**, dificultando enumeração de outra clínica.
- `list_scoped_admin_audit(admin_token, now)`: retorna exclusivamente eventos de emissão/revogação da clínica autenticada.

A tabela local `access_admin_audit` registra `event_id`, clínica, ID opaco do administrador, ID opaco da credencial gerida, ação `issue/revoke` e horário. **Não grava bearer tokens nem hashes de bearer tokens na auditoria.** O próprio segredo de `IssuedCredential` agora é excluído do `repr` padrão (inclusive para scripts de bootstrap) para reduzir vazamento acidental em logs.

**Importante:** este `AccessStore` usa credenciais locais fictícias, **não** OIDC, MFA, OAuth ou uma identidade empresarial verificada. Uma clínica real exigirá autenticação forte, segurança transacional distribuída, isolamento em banco/ambiente e aprovação LGPD. A emissão inicial `issue` permanece uma rotina de bootstrap confiável — o sistema real não pode oferecê-la a usuários HTTP.

## Painel local de leitura

`authenticated_server.py` foi ajustado para rejeitar `Host`, `Origin` e `Authorization` duplicados. Isso evita aceitar cabeçalhos que camadas HTTP intermediárias poderiam interpretar de maneiras diferentes. O painel continua apenas leitura, em loopback e sem HTTPS.

## Cobertura de regressão

- `test_tenant_scoped_credential_admin.py`: casos de criação/consulta/revogação só da própria clínica, funções restritas a admin, revogação paralela com exatamente um vencedor, auditoria segregada e persistente, replay, segredo ausente do SQLite e `repr`, token revogado/vencido/falsificado, validação de papel e prazo e conservação dos scripts de bootstrap.
- `test_dashboard_http_duplicate_headers.py`: servidor real em loopback com duas clínicas fictícias, recusando cabeçalhos repetidos/autenticação cruzada e garantindo que o painel jamais consulte outra clínica por escolha de token do solicitante.

Toda a bateria permanece sem dados pessoais/saúde reais, sem comunicações a pacientes, sem leitura/escrita Google nem comunicação Meta.

## Seis frentes NEXUS

1. **Segurança e segregação**: administrador só gerencia credenciais de sua clínica; trilha de auditoria mínima e tokens protegidos.
2. **Agenda, cancelamentos, preenchimento**: autorizações continuam sendo necessárias antes de enviar comandos ao serviço; o sistema não oferece vaga por ausência de evento.
3. **Google/Meta**: passos oficiais (OAuth e webhook HTTPS) **ainda não conectados** ao backend do NEXUS. Não afirmar integração operacional.
4. **Cobrança**: modelo **uma assinatura por clínica + franquia/excedente por paciente único efetivamente atendido pelo assistente**, sem cobrar mensagem, palavra, profissional ou enquete; custos de fornecedor ficam internos. Nenhuma fatura ativa.
5. **Captação**: demonstrações e prospecção apenas com autorização, hipóteses transparentes e dados fictícios.
6. **Experiência**: enquetes por prioridade de dia/horário e confirmação adicional; briefing exclusivamente motivo, primeira consulta ou retorno, exames e quais, outras informações em abas separadas.

## Pendências que impedem produção

Conector de identidade corporativa por clínica com MFA/OIDC e revogação segura; gestão de segredos e de papéis sem `issue` bootstrap; banco e auditoria multi-tenant de produção; contratos de retenção/LGPD; autenticação oficial Google com escopo por agenda e **escrita transacional separada**; WhatsApp Business/Meta oficial, HTTPS, autenticação de webhooks POST e políticas vigentes; backup, observabilidade, qualidade e piloto humano autorizado.

Esta rodada NÃO faz deploy, merge para `main`, emissão de faturas, acesso a prontuários, envio de mensagens, alteração de Google Agenda real ou qualquer operação no projeto NÁUTILOS.

Evidência final de CI: consultar a execução do commit mais recente do PR #25; não confundir commit registrado com teste aprovado.
