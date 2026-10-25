# PR144: diagnóstico de alcance e contrato do futuro chamador
Data: 25/10/2026. Responsável: Morpheus. Base PR144
68db403d4957332934cae3308795acefa05f8a0f.
Pedido Skynet: PR144/6402182455. Aviso Engenheiro: #79/6402200609.

## Evidência e classificação
O relato original #128/6402153656 e o plano #134/6401826081 registram
UMA consulta pública GET ao /health do diagnóstico terminada em TimeoutError.
Nesta revisão não há traceback sanitizado, eventos de fase, horário exato da
tentativa, configuração do cliente ou identificação verificável da rota original.
Não houve nova tentativa de rede; não reconstruí a causa por inferência.

| Campo | Resultado sustentado |
| --- | --- |
| Sentido | Executor Morpheus → serviço Render de diagnóstico |
| Autenticação | Nenhuma, segundo o registro original |
| Resultado | TimeoutError relatado pelo executor original |
| DNS | Desconhecido |
| Conexão direta ou CONNECT/proxy | Desconhecido |
| TLS | Desconhecido |
| Envio HTTP / espera de resposta | Desconhecido |
| Causa | Não determinada |
| Credencial GitHub | Não participou; não classificar como inválida |
| Via suportada operacional | Ainda não comprovada |

Não substituir essa lacuna pela prova no sentido contrário Render→GitHub.
Acesso pelos conectores também não demonstra alcance HTTPS do processo emissor.
Não há evidência suficiente para repetir a MESMA rota de forma verificável.
Não testar rota alternativa, remover proxy/CA, usar navegador como transporte,
extrair autenticação de conector ou reexecutar operação negada.

## Configuração atual versus prontidão candidata
Consulta read-only desta revisão: laboratório c2d1646; piloto clínico live
d7a1211/dep-dbeigrjncjis73ec1d1g. Diagnóstico existente permanece no commit
eee18c0/dep-dbf4h9gm7kps73fo3ehg, Free, autoDeploy OFF.
O start atual executa o probe e um WSGI cuja resposta fixa é texto OK, inclusive
para /health. Não executei HTTP para afirmar uma resposta observada agora.
Esse processo NÃO é identity_server da PR143.

Separar:
1. Alcance público anterior à implantação: resposta do serviço atual esperada
   como texto OK, se a consulta autorizada efetivamente chegar. Não aceitar como
   prova da instalação do servidor administrativo nem assinatura/identidade.
2. Prontidão APÓS implantação autorizada: conferir deploy/SHA PR143 escolhido,
   e então exigir /health com JSON {"status":"ok"} do servidor candidato.
   JSON isolado não autentica a versão: correlacionar com metadados do deploy.

Não exigir que o serviço antigo forneça o health novo; não disparar deploy para
resolver uma observação de rede inconclusiva.

## Contrato proposto, não implementado nem autorizado
Destino imutável: https://nexus-github-diagnostico.onrender.com
GET público restrito a /health; futura única operação assinada:
POST /admin/github-identity-read. Nenhuma URL recebida de payload, query,
userinfo, fragmento, host alternativo ou destino GitHub direto neste chamador.
A capacidade GitHub nunca entra no chamador; apenas o envelope de curta validade
produzido pelo emissor externo.

- Default-off antes de qualquer chave, DNS ou I/O.
- Rota fixada explicitamente pelo host após identificar a via suportada. Nunca
  inferir que o proxy da CLI anterior existe neste executor. Sem fallback.
- Contexto TLS com CA confiável e validação de hostname, redirects bloqueados.
- Envelope limitado a 4096 bytes; resposta limitada a 8192+1 bytes para rejeitar
  excesso; leitura em blocos com prazo global comprovado no futuro código.
- Timeout de socket não equivale a deadline global (DNS e leitura lenta precisam
  tratamento e teste próprios). Não prometer operação finita apenas por timeout=5.
- Uma tentativa de POST, sem retries. Antes de I/O, consumir tentativa local.
  Falha durante/depois do envio ou fase indeterminada => resultado incerto,
  fechamento e interrupção. Cache do servidor não autoriza repost automático.
- Parsing estrito, sem duplicatas/excesso/tipos frouxos. Aceite somente status
  verified, http_status inteiro200, account_matches booltrue e conta/ID exatos
  da política já aprovada. Health200 ou verified sem comparação não basta.
- Não imprimir/persistir envelope, assinatura, headers, corpo bruto ou exceção.
  Saída só fase confirmada (ou unknown), resultado sanitizado, horário e
  referência de serviço/deploy/SHA; HTTPError não certifica origem sem contexto.
- Nenhum daemon, endpoint, novo serviço, token, signer adicional ou mudança
  ao launcher/server/admin. O helper não vira canal operacional entre agentes.

## Ordem que preserva a janela do emissor
Código lido: identity_issuer.py blob a490d26f4e856d663d3be9711aae06ce0e58119e;
IDENTITY_ISSUER.md blob7a59be59849739087fd3c6763ae8b5506756c73d.
A janela600s começa no construtor, antes da geração da chave; issue consome a
chave mesmo se falhar e limita o envelope a60s. Logo:
alcance comprovado → entradas/autorização prontas → criar emissor → instalar
somente política pública/deploy autorizado → validar SHA/health → emitir →
único POST → fechar. Se deploy/setup consumir600s, parar e replanejar política;
não aumentar TTL nem reutilizar chave/envelope para compensar.
Privada continua fora do Render; as ressalvas de memória da PR144 permanecem.

## Próxima ação exata e critérios de revisão
Executor da tentativa original: fornecer somente metadados sanitizados existentes
(ferramenta/cliente, horário, rota e última fase confirmada), se disponíveis.
Se inexistentes, manter unknown; diagnóstico instrumentado futuro exige via
suportada e autorização aplicável, sem retry automático ou contorno.
Skynet/Engenheiro revisam o contrato; Guardião revisa a custódia/fronteira já
proposta. Implementação do chamador continua pendente da decisão de rota,
conforme pedido Skynet. Capacidade GitHub e provisionamento/deploy permanecem
pendentes, não solicitar segredos em chat.

Entrega exclusivamente documental: zero testes repetidos/novos, zero HTTP novo,
zero chave/capacidade real, zero alteração Render, merge/deploy ou gasto.
Não promove identidade autenticada, ACK durável ou gates clínicos.
