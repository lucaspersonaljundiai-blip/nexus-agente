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
