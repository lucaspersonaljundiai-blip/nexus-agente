# Retorno Google OAuth no Windows e WSL

Em 5 de novembro de 2026, com autorização do responsável, foi criado no Console Google um cliente web exclusivo do piloto local. O cliente do Render segue separado. A exportação do cliente local foi conferida contra o projeto e contra quatro endereços de retorno exatos em `https://localhost`. O arquivo e o perfil do NEXUS foram guardados em diretório Linux `0700`, com arquivos `0600`. A cópia de trânsito no Windows foi removida após comparação de conteúdo.

| Percurso | Evidência obtida |
| --- | --- |
| Google → retorno de identificação | Requisição HTTPS à autorização oficial, com cliente local, PKCE, `openid`, `state`, `nonce` e `prompt=none`, sem cookies. O Google devolveu 302 para o retorno exato e o mesmo `state`, com `interaction_required`. |
| Google → retorno de escrita | A mesma prova com `openid` e `calendar.events` devolveu 302, com o retorno e o `state` corretos e `interaction_required`. O teste terminou nessa resposta, sem autenticação, código ou troca por token. |
| Windows → NEXUS no WSL | `127.0.0.1:443` encaminhou TLS para `127.0.0.1:8765`. O cliente de teste, com emissor explícito e nome verificado, obteve 200 em `https://localhost/healthz` por TLS 1.3. O mesmo cliente recusou nome incorreto e emissor desconhecido. A ponte recusou HTTP simples. Os listeners do teste foram fechados. |
| Primeiro acesso | O modo `--localhost-tls --first-enrollment` serviu `/operator/enroll` em Gunicorn com o cliente web local e banco exclusivo. A página respondeu 200 com cookie Secure/HttpOnly/SameSite=Lax. A identificação sem o pareamento respondeu 403. O supervisor, o painel da agenda e o webhook ficaram fora desta aplicação. |
| Retorno de identificação em laboratório | Um PostgreSQL 18 descartável recebeu um candidato de teste criptografado após validação de um token RS256 emitido pela fixture, do `nonce`, da audiência e do `at_hash`. Assinatura inválida, `nonce` incorreto, repetição e revogação do privilégio de gravar candidato foram recusados. Nenhum candidato foi promovido. Banco, instância e chaves do ensaio foram removidos. |

## Identificação com uma conta Google no Chrome

Em 5 de novembro, às 23h26 (Brasília), o próprio NEXUS recebeu o retorno da identificação iniciada pelo operador no Chrome do Windows, após o pareamento da aba. O Chrome aceitou o certificado de `https://localhost`. O pedido ao Google usou apenas `openid`. A página de retorno mostrou “Identificação verificada. Aguardando aprovação humana privada.”

O PostgreSQL 18.6 exclusivo registrou um candidato criptografado. As contagens de aprovações, operadores cadastrados e sessões administrativas eram todas zero. O terminal de revisão privada terminou com código 1. Não foi possível confirmar que o operador conferiu o identificador antes do vencimento. Às 23h29, o controlador encerrou, o banco, a instância e o diretório temporários foram removidos e as portas usadas pelo teste foram liberadas.

Em **outro banco**, com uma identidade Google fictícia e um token assinado pela fixture, a aprovação privada com o sujeito ou a clínica incorretos foi recusada. O primeiro login com a conta aprovada consumiu a autorização de uso único e criou um operador e uma sessão. Tanto o login de uma conta diferente como uma repetição do retorno receberam HTTP 403.

Para usar a Agenda ainda são necessários o vínculo administrativo com a clínica e a agenda de teste, login do operador, consentimentos READ e WRITE e as políticas de operação. A escrita real será verificada por uma operação correlacionada na agenda de teste. O recebimento de mensagens reais da Meta continua dependente de um destino HTTPS acessível ao provedor e de participantes de teste autorizados.

[Registro da identificação real e encerramento](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/205#issuecomment-6675258219) · [Contagens sanitizadas dos dois ensaios](first-enrollment-local-20261105/identification-outcomes.json)

[Registro no GitHub](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/205#issuecomment-6674153472) · [Fluxo Google OAuth para aplicações web](https://developers.google.com/identity/protocols/oauth2/web-server)

O [ensaio reproduzível de primeiro cadastro](first-enrollment-local-20261105/README.md) usa um cliente fictício e cria a própria instância de PostgreSQL.
