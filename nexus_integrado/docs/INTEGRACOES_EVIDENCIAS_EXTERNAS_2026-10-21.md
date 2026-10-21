# NEXUS — Levantamento externo: Render e Google Agenda TESTES

Data: 21/10/2026. Somente leitura das ferramentas conectadas e do repositório privado. Este documento não contém dados de pacientes ou credenciais.

## Render: serviço existente

- Workspace previamente autorizado pelo proprietário: My Workspace.
- Serviço observado: nexus-demo-sandbox, ID srv-dbc7i13bc2fs73bii900.
- URL configurada: https://nexus-demo-sandbox.onrender.com/
- Tipo: web_service, **plano free**, branch configurada: work/hosted-demo-20261021.
- autoDeploy no, autoDeployTrigger off, previews off.
- Última implantação listada: dep-dbc7i1bbc2fs73bii9lg, status **live** em 21/10/2026, originada do commit eaeb33c1173849087918fb2dfed83bd5737a1743.
- Status live é **estado relatado pelo Render**, não prova de integração Meta/Google; o endpoint público não pôde ser verificado pela ferramenta de navegação nesta leitura.
- O serviço existente **NÃO acompanha automaticamente** as mudanças dos PRs #17, #18 ou #19. A branch work/hosted-demo-20261021 divergiu da branch de desenvolvimento (comparação GitHub: 71 commits adiante e 7 atrás no ramo de serviço). Não fazer force push, merge imprudente ou disparar deploy do commit errado.

## Google Calendar: calendário de testes

- Calendário secundário NEXUS — TESTES visível como proprietário pelo conector Google Calendar do ChatGPT.
- Pesquisa somente leitura de eventos entre 21/10/2026 00:00 BRT e 04/11/2026 00:00 BRT devolveu 0 resultados nessa consulta (não prova indisponibilidade nem ausência de eventos fora da janela).
- **Essa conexão pertence ao conector do ChatGPT, não é OAuth de servidor NEXUS.** Nenhuma credencial, token ou refresh token foi exportado ao código. Nenhum evento foi criado ou alterado.

## Próximas integrações

1. Revisar o delta entre a branch Render e o candidato testado. Planejar atualização somente da demonstração fictícia, mantendo produção desligada; se houver divergência, exigir merge revisado e CI da branch resultante.
2. Testar manualmente GET / e /healthz; comparar texto de health com modo fictional_readonly_demo. Render estar live não confirma todas as rotas da branch candidata.
3. Separadamente, configurar aplicativo OAuth próprio para calendário de testes com escopos mínimos e armazenamento seguro, revogação e auditoria antes de qualquer escrita.
4. Meta WhatsApp: usar canal/test phone oficial, autenticar webhooks e mapear click replies; nunca cadastrar pacientes reais na demonstração.
5. Não criar serviço novo, não contratar plano pago e não publicar backend com dados reais sem permissões específicas.

## Bloqueios preservados

O PR #19 é atualização **offline** em rascunho, sem merge em main. O ledger de custo não é conectado ao serviço público nem à API Meta. Nenhuma clínica contactada, nenhum paciente faturado, nenhuma consulta confirmada por esta rodada. NÁUTILOS intocado.
