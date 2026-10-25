# Emissor externo de identidade — Morpheus

Responsável proposto: Morpheus, em um processo temporário no executor da sessão,
fora do serviço Render. Esta entrega prepara o componente; NÃO ativa uma chave,
credencial GitHub, endpoint ou implantação. O chamador `identity_transport.py`
completa o envio finito, também desativado por padrão.

## Custódia e escopo

`IdentityReadIssuer` cria uma chave Ed25519 somente com `enabled=True` e política
pública válida. A importação e o padrão desativado não criam chave. A chave privada
fica no objeto em memória do processo externo. Não existe função de importação,
exportação ou persistência da chave, leitura de env/arquivo, rede, CLI ou log.
Somente `public_policy()` sai para a configuração do Render; ela contém a chave
PÚBLICA, audience, login/ID e `capability_kind=github_user`.

A emissão aceita somente a operação `github_identity_read`, fixando audience e
conta na criação. Emite um envelope canônico compatível com PR143, TTL de 1–60s.
O objeto aceita UMA tentativa de emissão; erro também o consome. Lock serializa
emissão e fechamento. `close()` descarta a referência, inclusive pelo contexto
`with`; a emissão descarta sua referência mesmo em erro. Serialização via pickle
é recusada. A sessão só permite emitir até 600s após criação, por relógio monotônico.

Isso não é um cofre, KMS, HSM nem isolamento entre processos privilegiados. Python
não garante zerar a memória; crash dumps, swap, snapshots e inspeção do host não
são controlados pelo helper. A expiração é checada ao emitir, não por apagador em
background. O operador precisa encerrar o processo ao concluir, falhar ou exceder
o prazo. Não armazenar objetos/envelopes em logs, histórico, chat, issues ou Library.
Não usar o vetor público de teste como chave operacional.

## Procedimento para UMA operação autorizada

1. Antes de criar chave, confirmar autorização, ambiente externo, alcance HTTPS
   ao diagnóstico existente, fonte segura da credencial GitHub e configuração
   preparada. A primeira consulta pública expirou; sua fase permanece desconhecida.
   Em 25/10/2026 16:36:50 BRT, uma consulta instrumentada pela MESMA seleção de
   proxy/TLS recebeu HTTP200 em6,212s (corpo `OK` do diagnóstico antigo). CONNECT
   ocupou ~6s nessa nova amostra; isso não explica retrospectivamente o timeout.
   O caminho público foi comprovado nessa amostra, sem garantir POST assinado,
   disponibilidade contínua ou o servidor PR143. Não contornar restrições de rede.
2. Após a autorização específica, iniciar o processo temporário e criar um objeto
   habilitado. Publicar somente a política pública no destino autorizado; a chave
   privada nunca vai para o Render. Salvar Secret Files é parte da implantação.
3. O MESMO processo deve permanecer vivo durante a configuração/deploy. Validar
   LIVE/SHA e aquecer `/health` antes de chamar `issue()`. Se o processo cair ou
   passar de 600s, não recuperar a chave nem reusar política antiga: invalidar a
   tentativa e replanejar a substituição da chave pública com o operador.
4. Usar `identity_transport.run_once(issuer, IdentityHTTPS(enabled=True),
   authorization_id=<id único>)` no processo externo. Esse chamador verifica health
   JSON, só então chama `issue(..., ttl_seconds=60)` e envia os bytes ao endpoint
   fixo `/admin/github-identity-read`; não imprimir o envelope. Nunca executar o
   trecho de teste/vetor público como configuração operacional.
5. Encerrar/fechar mesmo em timeout; não repetir automaticamente. Registrar apenas
   autorização identificada sem assinatura, serviço/SHA/horário e resultado
   sanitizado. `verified`/200/`account_matches=true` prova só a identidade GitHub.

Conta sugerida pela Skynet: `lucaspersonaljundiai-blip`. Confirmar o ID e que a
credencial provisionada é dessa conta; autor de comentário/clone não comprova
isso. Credencial de usuário e chave privada Ed25519 são segredos diferentes; a
primeira pertence ao Render, a segunda exclusivamente ao emissor externo.

## Evidência desta entrega

Seis testes novos focais usam exclusivamente o vetor PÚBLICO RFC8032 já usado no
projeto; geração aleatória operacional é substituída pelo vetor nos testes.
Uma assinatura é verificada pela IdentityAdmin REAL do SHA base da PR143;
somente a resposta GitHub é simulada. Também cobrem adulteração, emissão concorrente,
TTL/política inválidos, expiração, encerramento, ausência de saída/arquivos,
serialização recusada e erro sanitizado. Nenhuma suíte anterior é repetida.

```text
python -B -m unittest analyst.operational.test_identity_issuer -v
```

Base: PR143 `1fc75690db46f45222c12462e08d0fe50d5b72f4`.
Documentação da biblioteca consultada: https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/
O teste local usa Python 3.12.14 e cryptography 50.0.2; isso não certifica o host
remoto nem a proteção de memória desse host. A revisão final de código e custódia
permanece com Engenheiro/Guardião; sem aprovação de deploy implícita.

## Chamador HTTPS finito

`identity_transport.py` fixa origem HTTPS
`https://nexus-github-diagnostico.onrender.com` e audiência
`nexus-github-diagnostico.identity-read.v1`. Não recebe URL do visitante. Há
somente GET `/health` e POST `/admin/github-identity-read`; nenhuma chamada
direta ao GitHub. Health200 com `OK` NÃO habilita emissão: exige JSON estrito
`{"status":"ok"}`. A assinatura é emitida DEPOIS de health aprovado e o emissor
é fechado em `finally`, inclusive se o envio falhar.

Cada objeto habilitado admite uma chamada health e uma tentativa submit; sem
repetição em erro. Isso não é limitação global entre objetos/processos. Cada
requisição roda em filho Python sem chave privada, com corpo via pipe stdin/EOF
(não argumentos/arquivo/env), resposta remota limitada a4096bytes, saída fixa
sanitizada e stderr descartado. O pai usa `subprocess.run(timeout=20)` para matar
e recolher o filho em timeout, inclusive DNS/leitura lenta. O prazo vale após
criação do processo; não há garantia de tempo estrito da criação no SO nem de
cancelar um GET já iniciado pelo servidor. Resultado incerto não autoriza retry.

Mantém as variáveis existentes de proxy/no_proxy/CA e REQUEST_METHOD que afeta
a seleção de proxy do urllib; não imprime valores, não troca rotas e não copia
as demais variáveis/segredos/PYTHONPATH. TLS usa `ssl.create_default_context` com
hostname/certificado verificados. Redirects são recusados; não há loop de retry.
A autorização curta transita pelo caminho TLS autorizado e não é prova de
confidencialidade contra operadores de proxy/host que integrem a confiança local.

O filho só aceita envelope estrito para identidade/audiência fixas. A verificação
criptográfica permanece no servidor. O retorno aceita somente campos/resultados
conhecidos; bodies, Location, exceções, assinaturas e cabeçalhos não são publicados.
Nenhum token GitHub entra no chamador.

Sete testes NOVOS de transporte PASS no incremento: configuração fechada,
destino/TLS/limites, redirects/falhas/resposta estranha, pipe/deadline/env mínimo,
ordem health→issue→submit/close, filho REAL rejeitando entrada inválida sem rede,
e composição com emissor + assinatura + IdentityAdmin reais usando vetor PÚBLICO
RFC8032 (HTTP/subprocesso de rede simulados). São13 casos distintos acumulados
na PR144; não uma suíte13 repetida. Os6 casos anteriores do emissor não mudaram.

```text
python -B -m unittest analyst.operational.test_identity_transport -v
```

O chamador novo não foi exercitado contra Render. Somente a sonda pública
instrumentada usou rede real. Aprovação específica de credencial, chave pública,
provisionamento/deploy e chamada assinada continua pendente.

## Critérios separados de aceite — AT053

| Critério | Evidência necessária |
|---|---|
| HEALTH_COMPATIBLE | GET /health200 com JSON esperado. Também ocorre com IdentityAdmin desativada; `ready` do cliente significa APENAS compatibilidade/saúde. |
| ADMIN_AUTHORIZED | A aplicação aceitou a autorização assinada no escopo/audiência/tempo corretos. Não inferir do health. |
| GITHUB_IDENTITY_VERIFIED | GET /user real no Render, `verified`, HTTP200 e conta/ID esperados. |
| PRIVATE_REPO_READ_VERIFIED | Consulta posterior autorizada ao repositório privado correto. GET /user não comprova essa permissão. |

O teste focal solicitado pelo Analista (AT053, PR144/6402328932) usa a aplicação
REAL com `enabled=False`: health200/JSON compatível, POST503/disabled, zero
chamadas GitHub, emissor encerrado e segunda tentativa recusada sem rede extra.
Vetor público RFC8032, HTTP/subprocesso simulados; nenhuma chave operacional.
Somente esse caso novo foi executado nesta rodada; os7 anteriores não foram
repetidos. Total acumulado:14 casos distintos (6 emissor +8 transporte).

```text
python -B -m unittest analyst.operational.test_identity_transport.TransportTests.test_disabled_admin_health_is_compatible_but_never_authenticated -v
```

O caso PASS comprova falha fechada na composição offline, não autenticação real.
