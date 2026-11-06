# Retorno Google OAuth no Windows e WSL

Em 5 de novembro de 2026, com autorização do responsável, foi criado no Console Google um cliente web exclusivo do piloto local. O cliente do Render segue separado. A exportação do cliente local foi conferida contra o projeto e contra quatro endereços de retorno exatos em `https://localhost`. O arquivo e o perfil do NEXUS foram guardados em diretório Linux `0700`, com arquivos `0600`. A cópia de trânsito no Windows foi removida após comparação de conteúdo.

| Percurso | Evidência obtida |
| --- | --- |
| Google → retorno de identificação | Requisição HTTPS à autorização oficial, com cliente local, PKCE, `openid`, `state`, `nonce` e `prompt=none`, sem cookies. O Google devolveu 302 para o retorno exato e o mesmo `state`, com `interaction_required`. |
| Google → retorno de escrita | A mesma prova com `openid` e `calendar.events` devolveu 302, com o retorno e o `state` corretos e `interaction_required`. O teste terminou nessa resposta, sem autenticação, código ou troca por token. |
| Windows → NEXUS no WSL | `127.0.0.1:443` encaminhou TLS para `127.0.0.1:8765`. O cliente de teste, com emissor explícito e nome verificado, obteve 200 em `https://localhost/healthz` por TLS 1.3. O mesmo cliente recusou nome incorreto e emissor desconhecido. A ponte recusou HTTP simples. Os listeners do teste foram fechados. |
| Primeiro acesso | O modo `--localhost-tls --first-enrollment` serviu `/operator/enroll` em Gunicorn com o cliente web local e banco exclusivo. A página respondeu 200 com cookie Secure/HttpOnly/SameSite=Lax. A identificação sem o pareamento respondeu 403. O supervisor, o painel da agenda e o webhook ficaram fora desta aplicação. |
| Retorno de identificação em laboratório | Um PostgreSQL 18 descartável recebeu um candidato de teste criptografado após validação de um token RS256 emitido pela fixture, do `nonce`, da audiência e do `at_hash`. Assinatura inválida, `nonce` incorreto, repetição e revogação do privilégio de gravar candidato foram recusados. Nenhum candidato foi promovido. Banco, instância e chaves do ensaio foram removidos. |

O navegador do operador ainda precisa confiar no certificado local e o operador precisa concluir a identificação e os consentimentos. A autorização oficial será verificada no NEXUS com o vínculo de operador, clínica e agenda de teste, as políticas e a resposta do provedor. O laboratório não criou um evento. Para uma entrega real da Meta, os servidores da Meta precisam alcançar um webhook HTTPS autorizado.

[Registro no GitHub](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/205#issuecomment-6674153472) · [Fluxo Google OAuth para aplicações web](https://developers.google.com/identity/protocols/oauth2/web-server)

O [ensaio reproduzível de primeiro cadastro](first-enrollment-local-20261105/README.md) usa um cliente fictício e cria a própria instância de PostgreSQL.
