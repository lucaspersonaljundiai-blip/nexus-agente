# Hospedagem de teste NEXUS

Adaptação operacional isolada: `hosted_demo.py` serve apenas a fixture fictícia versionada da rodada 4. Não importa os servidores locais, não abre banco, não recebe cadastro e não tem credenciais nem chamadas externas. GET/HEAD apenas; qualquer tentativa de gravação retorna 405. Caminhos de arquivos e parâmetros são recusados. Página sem scripts, CSP restrita e sem indexação.

## Render

- Serviço web Python, plano `free`, workspace previamente autorizado.
- Branch própria: `work/hosted-demo-20261021`; nenhum merge automático do PR #7.
- Build: `pip install -r nexus_integrado/requirements-hosted-demo.txt`
- Start: `gunicorn --chdir nexus_integrado hosted_demo:application --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 30 --limit-request-line 2048 --limit-request-field_size 4096`
- Auto-deploy desligado para controlar publicações.
- Health: `/healthz`; resultado fictício: `/api/demo`.
- Nenhuma variável secreta, banco pago ou disco é necessário.

Plano gratuito suspende por inatividade e não é operação 24h nem ambiente de produção. Não inserir dados reais. A aplicação não precisa de persistência; todos os dados retornados são fixtures imutáveis. Conta pode ter limites de tráfego/build; não ativar recursos pagos.

## Verificação

`cd nexus_integrado && python -m unittest discover -s tests -p test_hosted_demo.py -v`

Seis testes de fronteira: saúde sem falsas integrações, métodos de gravação bloqueados, arquivos/rotas não expostos, parâmetros recusados, fixture imutável e cabeçalhos de segurança. A suíte do motor já validada não precisa ser repetida para esta adaptação isolada.

Após implantação: confirmar estado `live`, GET /healthz, GET /api/demo, POST bloqueado e ausência de erro de inicialização. Não considerar criação do serviço como implantação concluída.

Próxima etapa real: backend autenticado e armazenamento apropriado antes de OAuth Google, webhook Meta ou pacientes. Este adaptador não implementa essas funcionalidades e não libera nenhum dos nove gates de produção.


## Atualização de interface clicável (21/10/2026)

O serviço existente no workspace **My Workspace** é `nexus-demo-sandbox`, plano do serviço `free`, URL `https://nexus-demo-sandbox.onrender.com`, branch `work/hosted-demo-20261021`, auto-deploy **desligado**. A implantação anterior do commit `eaeb33c1173849087918fb2dfed83bd5737a1743` foi confirmada como `live` no Render. O registro da aplicação mostra `GET /` e `GET /healthz` com HTTP 200. O verificador externo de URLs pode não alcançar hosts `onrender.com`; nesse caso a fonte da evidência são os logs oficiais do Render, não uma resposta HTTP externa suposta.

Nesta atualização, `hosted_demo.py` passou a carregar `hosted_demo_contract.py` (validação rígida da fixture ao iniciar) e `hosted_demo_journey.py` (links GET puramente estáticos para escolher **dia** ou **horário**, chegar à página de revisão, briefing fictício e modelo comercial). Incluídos `tests/test_hosted_demo_contract.py` e `tests/test_hosted_demo_journey.py`. O site não recebe nomes, telefone, exames reais, pagamentos nem confirmações; as novas páginas são apenas uma demonstração visual.

**Importante:** o serviço do Render permanece atrelado a esta branch e com publicação automática desligada. *Salvar código no GitHub não faz deploy*. Antes de acionar uma única publicação manual do serviço existente, confirmar CI nesta branch e checar que `hosted_demo.py` é o único aplicativo de entrada. Não criar outro serviço e não trocar para plano pago. Depois do deploy, confirmar no Render o commit e o estado `live`, e verificar `GET /simulacao` além dos endpoints antigos.

O Blueprint experimental em outra branch não altera a configuração já existente deste serviço; especificamente, seu `buildCommand` atual instala as dependências e **não executa automaticamente** o gate de build do Blueprint. A validação do GitHub e a checagem estática da fixture na inicialização são as proteções atuais. Migração a backend autenticado é trabalho separado, dependente dos nove gates de produção.
