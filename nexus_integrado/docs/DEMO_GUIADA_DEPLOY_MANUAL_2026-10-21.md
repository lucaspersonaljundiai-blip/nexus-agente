# NEXUS — Demonstração guiada e implantação manual (cinco frentes)
Data: 21/10/2026. Base: PR #16, **1.784 testes offline aprovados**. Estado: sandbox de demonstração, **não é produção**.

## Objetivo
Disponibilizar para revisão comercial uma jornada clicável realmente útil, mas construída 100% por páginas estáticas e dados fictícios. A interface não tem telefone, login, formulários, JavaScript, banco de dados, consultas ao Google, webhook Meta ou cobrança.

## Entregas nas cinco frentes

**1. Segurança.** O site responde apenas a caminhos de uma lista imutável; qualquer rota não prevista retorna 404, parâmetros de URL retornam 400, e POST/PUT/PATCH/DELETE retornam 405. Sem CORS aberto; cabeçalhos contra cache, indexação e incorporação por iframe mantidos. Nenhum corpo recebido é lido ou refletido. `scripts/check_demo_release.py` é um gate de build offline que exige estas propriedades e a fixture imutável.

**2. Atendimento e agenda.** Em `/simulacao`, o visitante percorre por links três preferências: **dia**, **horário** ou **sem preferência**. Se escolher dia, são mostrados horários desse dia; se escolher horário, dias com aquele horário; no modo livre, combinações. Todas as opções são **Dia A / Dia B** e **09h / 14h**, um cenário imaginário e independente da fixture anterior. A etapa final é **revisão**, nunca confirmação. O protótipo real futuro deve reconsultar a agenda autorizada e pedir confirmação separada antes de gravar. Há página informativa com as três informações exatas do briefing: motivo, primeira consulta/retorno, exames e quais; cadastro/histórico fora do briefing.

**3. Integrações e hospedagem.** `render-demo-sandbox.yaml` é um **Blueprint opcional**, não o arquivo padrão `render.yaml`, para que nenhum serviço seja criado automaticamente. Ele declara **um único serviço Python, plano `free`, deploy manual (`autoDeployTrigger: off`), previews desligados**, nenhum banco, disco ou segredo, rota `/healthz`, e somente `hosted_demo:application`. O build executa primeiro o gate `python nexus_integrado/scripts/check_demo_release.py`. O serviço não deve ser criado até haver autorização de acesso Render↔GitHub ao repo privado e confirmação explícita do workspace.

**4. Cobrança.** `/simulacao/clinica` explica uma assinatura por clínica, franquia de pacientes **únicos efetivamente atendidos** pelo assistente, e excedente por paciente. Preços não são exibidos como oficiais; custos por mensagens são internos. Nenhuma ação em páginas pode contar paciente faturável ou gerar fatura.

**5. Captação.** O site pode demonstrar as vantagens de fluxo por clique a clínicas interessadas, sem pedir cadastro, disparar mensagens, identificar leads ou assumir consentimento. Qualquer campanha/prospecção real precisa de autorização B2B e critérios de qualificação.

## Como revisar offline

- `cd nexus_integrado && python scripts/check_demo_release.py`: verifica o Blueprint seguro, fixture, exatamente as rotas autorizadas, métodos de escrita bloqueados, política de cabeçalhos e não utilização de dados reais.
- `cd nexus_integrado && python -m unittest discover -s tests -p 'test_hosted_demo_journey.py' -v`: jornada clicável por dia/horário.
- `cd nexus_integrado && python -m unittest discover -s tests -p 'test_demo_release_blueprint.py' -v`: configuração gratuita/manual.
- `cd nexus_integrado && python scripts/run_test_shards.py`: regressão integrada.

**Resultado numérico só deve ser declarado depois do CI da branch atual.**

## Como preparar a publicação, quando autorizada

1. Conferir o PR, validar os testes do último commit, a fixture, o HTML e o gate de release.
2. Confirmar qual workspace do Render o proprietário autoriza, e conceder ao Render **somente** acesso ao repositório privado `nexus-agente`. Não tornar o repositório público.
3. No Render, importar manualmente `render-demo-sandbox.yaml` e selecionar a branch de demonstração. Conferir **plano `free` e auto-deploy desligado** antes de qualquer confirmação.
4. Depois da publicação, verificar GET `/`, `/simulacao`, `/simulacao/dia`, `/simulacao/horario`, `/simulacao/clinica`, `/api/overview` e `/healthz`, além de POST=405, sem cookies/segredos e sem dados reais. Não alegar implantação até que esteja `live`.
5. **Separadamente**, planejar backend autenticado por clínica, OAuth Google teste, WhatsApp Meta sandbox, conciliação de agenda, segurança de banco de produção, LGPD e nove gates. Nada disso foi provado por estas páginas.

## Avisos
O Render pode suspender instâncias gratuitas após inatividade e possui limites de uso incluído: a demonstração **não é serviço 24/7 de clínica**. Citar o plano gratuito não garante ausência de excedentes ou outros custos externos em toda a conta; inspecionar o plano antes de confirmar criação. Não instalar plano pago.

Nenhuma clínica foi prospectada, paciente atendido, consulta marcada, mensagem enviada, contrato firmado, cobrança emitida ou atualização no NÁUTILOS. `main` preservada.
