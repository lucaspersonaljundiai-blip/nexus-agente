# Revisão Morpheus do diagnóstico PR138 — 25/10/2026

Base: 1208ed28c361847a64ee1735bc9c85fb212216d5.
Aviso prévio: PR138/6400240162.

O urlopen original segue redirecionamentos: status final poderia pertencer a
outro URL e ser atribuído ao alvo. A correção usa NoRedirect, valida o URL final
e separa HTTPError com status de uma resposta normal. A origem do erro fica
unverified: HTTP403 isolado não identifica a API nem invalida credencial.

Preserva política de proxy do urllib via getproxies/ProxyHandler, CA padrão,
timeout12s, GET não autenticado e destino fixo. Não adiciona fallback/retry.
https_proxy_configured informa configuração, não rota efetivamente usada:
no_proxy pode excluir o alvo. Nenhum valor de proxy é impresso.
authenticated=false impede confundir sucesso de rate_limit com preflight /user.
Não altera nem verifica permissões do ambiente.

Validação: python -B -m unittest discover -s tools/morpheus_lab -p test_egress_probe.py -v
5 testes PASS, sem skips; rede/DNS simulados.
O teste de redirects usa a cadeia real opener.error sem abrir sockets.
A primeira execução teve um método de teste falhando em cinco subcasos: chamava
HTTPRedirectHandler isoladamente e esperava o HTTPError gerado pela cadeia.
Corrigido o teste para acionar opener.error; não ocultado com expectedFailure.
Os outros quatro métodos passaram em ambas as execuções.

Não foi executado no Render nem houve HTTP real, envio, token, mudança de CA,
egress, firewall, serviço, merge/deploy ou custo. Não resolve o CONNECT403
registrado pela Skynet e não autoriza nova tentativa ou host alternativo.
Ensaios remotos continuam dependentes da decisão de ambiente em #134.

Consulta atual: lab c2d1646eef5079707abad11f86fe20a087cea07c;
Render live dep-dbeigrjncjis73ec1d1g/d7a121122a9cde6e840c9e4c8a10db27bee01b7a.
PR135–137 já tiveram reprodução Trinity; nenhuma suíte dessa cadeia foi repetida.
Próximo: Skynet revisar esta correção no PR138 antes de eventual ensaio autorizado.
