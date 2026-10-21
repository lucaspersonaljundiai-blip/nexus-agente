# Implantação externa verificada — NEXUS

Data: 21/10/2026, 13h31 (America/Sao_Paulo).

## Resultado

Atualização manual do serviço existente `nexus-demo-sandbox`, workspace My Workspace, plano free, auto-deploy desligado. Nenhum serviço adicional criado.

- Commit publicado: `32f9688ed095f17d48d31a9639fa95aeef85aa94`.
- Branch: `work/hosted-demo-20261021`.
- CI remoto do commit: https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39584457719 — completed/success; job offline-tests e etapa Run all offline NEXUS tests without secrets aprovados. Não foi repetida a regressão.
- Deploy: `dep-dbceh5l9fdbs73aru9bg`, estado `live`, concluído em 2026-10-21T16:31:19.38995Z.
- URL: https://nexus-demo-sandbox.onrender.com/simulacao

## Verificação HTTP após a atualização

18 caminhos responderam HTTP 200: /, /simulacao, /api/demo, /api/overview, /healthz, /simulacao/dia, /simulacao/horario, /simulacao/livre, /simulacao/dia-a, /simulacao/dia-b, /simulacao/hora-09, /simulacao/hora-14, as quatro páginas /simulacao/revisar-{a,b}-{09,14}, /simulacao/briefing e /simulacao/clinica. Links internos percorridos automaticamente. Todas essas respostas apresentaram Cache-Control: no-store e ausência de Set-Cookie.

POST vazio /simulacao: 405. GET /simulacao?probe=1: 400. GET /nonexistent-probe: 404. Os três resultados corresponderam ao contrato esperado. Não foram enviados dados pessoais.

Logs oficiais consultados após início do deploy não apresentaram entradas de nível error na janela consultada; isso não comprova ausência permanente de erros. Logs de aplicação confirmaram respostas 200 da jornada nova.

## Limites e próxima dependência

A publicação contém apenas páginas fictícias de leitura, sem cadastro, persistência, envio WhatsApp, acesso Google ou faturamento. Não comprova prontidão clínica. O candidato offline PR #25 e main não foram modificados nesta operação. Não houve alteração no NÁUTILOS.

Próximos bloqueios externos: OAuth próprio do backend NEXUS e credenciais oficiais Meta, além dos gates de infraestrutura/autenticação/piloto documentados. A conexão Google Calendar do ChatGPT não fornece OAuth ao backend. Não solicitar senha por chat.

Este registro é posterior à publicação e não faz parte do commit publicado. Auto-deploy permanece desligado; a gravação deste documento não implica outra implantação.
