# Trinity — inventário documental do aceite E2E (somente offline)

**Fronteira de responsabilidades:** esta entrega é da Trinity, referente aos dez critérios da matriz [#47](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47). Não implementa nem testa OAuth, PostgreSQL, Meta, WhatsApp, calendário, agenda, webhook, recibos ou fluxos operacionais. Essas frentes pertencem à Skynet e ao Morpheus conforme a [coordenação #44](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/44) e o [piloto #46](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46).

## Problema delimitado

Os registros de CI locais e de sandbox aparecem próximos dos critérios de aceite. Sem separar a **classificação de alegações** da **aprovação humana**, há risco de tratar sucesso de testes simulados, ou de PostgreSQL isolado, como comprovação de integração WhatsApp → agenda Google → recibo de entrega. O contrato abaixo prepara uma revisão documental disciplinada, sem presumir provedor conectado.

## Uso, sem rede e sem dados pessoais

A partir da pasta nexus_integrado, executar:

    python trinity_acceptance.py /caminho/para/manifesto_sanitizado.json
    python -m unittest discover -s tests -p 'test_trinity_acceptance.py' -v

Exemplo estrutural com **nenhuma evidência aprovada nem executada**, não um registro de execução real:

    {
      "schema_version": 1,
      "base_commit": "1fdd98a15ec843d6eb4fdbfc14669fe5e6fa278c",
      "records": []
    }

Para incluir um registro documental novo, acrescente um objeto com gate (1–10), environment (offline_mock ou provider_sandbox), result (passed, failed, not_run), commit (SHA completo) e, quando executado, evidence_url HTTPS diretamente no mesmo repositório GitHub. Uma falha observada prevalece sobre qualquer aprovação alegada. Campos adicionais, incluindo nomes, mensagens, tokens e relatos clínicos livres, são recusados para reduzir armazenamento indevido de dados.

**Checagem incremental de consistência de SHA:** se `evidence_url` incluir um SHA Git completo (40 hexadecimais) nas rotas `/commit/<sha>` ou `/blob/<sha>/...` do repositório, esse SHA deve coincidir com `record.commit`, ignorando apenas maiúsculas/minúsculas. Um manifesto contraditório é recusado com exit 2, sem reproduzir o link informado. Links para Actions, issues, PRs e referências móveis sem SHA imutável continuam estruturalmente permitidos, mas **não têm versão nem existência verificadas por esta checagem**. Isso não substitui a análise independente do registro, da branch, dos logs e da integração real.

O leitor JSON da CLI também **rejeita chaves repetidas em qualquer objeto**, inclusive com nomes escritos por escape Unicode. Sem isso, o parser padrão do Python poderia aceitar `"result": "failed", "result": "passed"` e descartar silenciosamente a falha. A CLI devolve exit code 2 com mensagem genérica, sem reproduzir nomes nem valores do documento. Esta checagem só atua na leitura de arquivo pela CLI; a função `evaluate` recebe objetos Python já analisados e não pode detectar duplicatas anteriores ao parse.

O retorno informa no_evidence, not_executed, failure_reported, local_only ou provider_claim_needs_independent_review. **A ferramenta NÃO consulta o GitHub, valida assinaturas, compara branches, verifica links, confirma o ambiente alegado nem marca qualquer etapa PASSOU.** Mesmo quando todos os dez registros alegam provider_sandbox/passed, o resultado continua sendo **dez alegações aguardando revisão independente**, sem nota de prontidão.

O status de saída 0 da CLI significa apenas JSON estruturalmente válido. Nunca significa piloto aprovado. A verificação das provas e o ato de atualizar a matriz #47 pertencem à auditoria independente e humana; a Trinity não pode aprovar automaticamente seu próprio código. Testes operacionais e execução de CI permanecem com o Morpheus; as integrações externas permanecem com a Skynet.

## URLs com caracteres ambíguos (endurecimento 23/10/2026)

O inventário rejeita agora **whitespace cru, controles ASCII (inclusive TAB/LF/CR e DEL) e barras invertidas** no texto original de `evidence_url`, **antes** de utilizar `urllib.parse.urlsplit`. Esse parser normaliza silenciosamente determinados caracteres: uma URL contendo TAB no hostname, por exemplo, podia ser aceita como se tivesse sido escrita diretamente com `github.com`. Também são recusados espaços crus no caminho e controles iniciais. Links HTTPS GitHub usuais continuam aceitos; espaços percent-encoded em nomes de arquivo podem ser representados com `%20`. Testes da própria Trinity cobrem rejeição, preservação dos links válidos e mensagem genérica da CLI sem eco do valor contaminado.

**Checagem após percent-decoding (23/10/2026, ~12h30 BRT):** a inspeção do texto cru não bastava: `%0A`, `%09`, `%7F` e `%5C` no caminho do link passavam pela validação porque só surgiam como controles ou barra invertida após `unquote`. O inventário agora recusa no caminho decodificado controles ASCII, DEL, barra invertida e whitespace não convencional. `%20` continua permitido para espaços em nomes de arquivos versionados. A checagem é exclusivamente estrutural, sem buscar a URL ou verificar o destino efetivo.

Este controle verifica **higiene e consistência textual**, não autenticidade, existência do commit, correspondência entre run e versão, certificação do ambiente ou aprovação E2E. URLs percent-encoded ainda dependem de revisão independente. A mudança não toca a infraestrutura, nem os testes operacionais ou integrações da Skynet/Morpheus.

## Proveniência e limites

- Base original para esta adição isolada: main@1fdd98a15ec843d6eb4fdbfc14669fe5e6fa278c em 23/10/2026. Os PRs #39, #41, #59 e #61 continuam fora da branch.
- A execução de CI nos PRs de integração, ainda que verde, não substitui um único fluxo E2E com provedores reais. O PR #61 descreve testes PostgreSQL reais isolados, não comprovação do fluxo inteiro.
- O inventário não abre conexões, não modifica banco ou calendário, não faz deploy, não envia mensagens e não toca credenciais.
- Futuro: após Skynet e Morpheus entregarem evidências sanitizadas verificáveis, um revisor independente poderá confrontar cada alegação com a versão exata do código e registrar o aceite manual na #47. Não antecipar esses aceites.

## Checagem de percent-escapes e UTF-8 inválido — 23/10/2026, ~13h30 BRT

Uma regressão local na versão anterior demonstrou que nomes de arquivo contendo escapes percentuais malformados (`%GG`, `%2`) ou bytes UTF-8 inválidos (`%FF`, `%C3%28`) passavam por `urllib.parse.unquote`: escapes malformados permaneciam como texto literal e sequências inválidas eram substituídas pelo caractere Unicode U+FFFD. A validação documental tratava esses links ambíguos como estruturalmente aceitos, embora não houvesse comprovação de destino. O módulo passou a recusar escapes `%` sem dois dígitos hexadecimais e a decodificar o caminho com UTF-8 estrito. URLs válidas com `%20`, `%25` e UTF-8 legítimo (ex.: `caf%C3%A9`) continuam permitidas; qualquer alegação de provedor segue sem aprovação automática. Testes de regressão cobrem as rejeições, preservação dos casos válidos e saída da CLI sem eco da URL rejeitada.

**Limite:** esta é uma checagem textual offline, que não resolve redirects, verifica existência de evidência, lê workflow/commit nem comprova uma integração real. Continua obrigatória a revisão independente da versão, ambiente, execução e critérios #47.

## Resiliência do leitor de JSON em limites de parser (Trinity, 23/10/2026)

Após proposta de revisão Work (PR #62, comentário 6367609111; commit candidato `57f35d98f83e92bc9c279b779ceaf059e86f212c`), Trinity incorporou proteção mínima de `ValueError` e `RecursionError` na fronteira CLI. O parser Python pode levantar essas exceções para números JSON com mais dígitos que o limite do interpretador e documentos aninhados demais, mesmo quando o manifesto tem menos de 1 MB. O CLI deve devolver código 2 e mensagem genérica sem traceback nem eco de dados; `EvidenceContractError` conserva sua mensagem sanitizada.

Dois testes focais foram acrescentados à suíte própria para esses casos. Não se altera o limite nativo de dígitos, não se amplia o tamanho máximo de entrada, nem se aceita manifesto inválido. Isso fortalece a confiabilidade do inventário **offline**; não valida GitHub remotamente nem libera gates de integração. A correção sugerida pelo Work foi avaliada e adotada pelo responsável Trinity, conforme diretriz #69.

## Forma de permalinks GitHub commit/blob — 23/10/2026

O inventário rejeita agora dois formatos incompletos/inconsistentes de URL de evidência: `/blob/<ref>` sem um caminho de arquivo e `/commit/<ref>/segmento-extra` com caminho excedente. Um permalink de commit tem exatamente um identificador após `commit/`, enquanto um link de arquivo `blob/` necessita `<ref>/<caminho-de-arquivo>`. Referências móveis como `blob/main/docs/arquivo.json` continuam **estruturalmente** permitidas, mas sem confirmação de que apontam para o commit declarado. Se o ref for SHA de 40 hexadecimais, permanece obrigatório o vínculo textual ao campo `commit`. Os testes próprios reproduziram três subcasos de aceite indevido antes da correção e preservaram os links de controle.

Esta melhoria valida **somente o formato do texto do link**. Não testa se o arquivo ou commit existe, se houve execução, se o GitHub corresponde ao manifesto nem se provedores reais funcionaram. Nenhum critério E2E é aprovado automaticamente.

## Identidade de registros duplicados por SHA (Trinity, 23/10/2026)

Dois registros que diferem **somente na caixa das letras A–F do SHA completo**
representam o mesmo commit Git, não duas evidências. O inventário agora
normaliza `record.commit` em minúsculas **somente ao construir a chave de
deduplicação**; entradas de commits realmente distintos seguem independentes.
Regressões próprias cobrem a rejeição por `evaluate` e CLI (exit 2) e o caso
de controle com commits distintos. Não há autenticação de commit ou link,
consulta ao provedor ou aprovação automática por essa normalização.

## Caracteres Unicode de formatação invisíveis ou bidirecionais — 23/10/2026

A validação de `evidence_url` agora recusa caracteres Unicode de categoria `Cf` (formatação) no endereço original **ou** após a decodificação percentual do caminho. Exemplos reproduzidos antes da correção: U+200B (zero-width space), U+200E (marca LTR), U+202E (inversão de direção) e U+2066 (isolamento de direção). Esses caracteres podiam passar como parte do nome de arquivo no GitHub apesar de tornar uma referência de evidência visualmente ambígua. A restrição é deliberadamente conservadora: nomes de arquivo que usem esses caracteres precisam de outro link documental sem tais caracteres. Espaços codificados como `%20` e Unicode visível legítimo continuam permitidos.

Há regressões para URLs literais e percent-encoded, saída de erro sanitizada (exit 2), e controles de arquivos válidos sem aprovação automática. Isso é **apenas higiene documental local**: não verifica o destino da URL nem uma execução no provedor e não altera a matriz de aceite #47 por si só. Revisão independente do PR segue obrigatória.

### Unicode C1 e substitutos inválidos (23/10/2026)

O contrato também rejeita caracteres de controle C1 (categoria Unicode `Cc`, por exemplo U+0080 e U+009F) e substitutos Unicode isolados (`Cs`, por exemplo U+D800), tanto em URLs literais quanto após decodificação percentual do caminho. A versão anterior barrava C0, DEL e formatadores invisíveis `Cf`, mas permitia parte de C1 e um substituto cru; os casos são agora regressões negativas. Esta checagem é *somente documental* e não prova existência de URL, segurança de runtime ou conexão a provedores. Espaço válido codificado por `%20` e UTF-8 normal em nomes de arquivo permanecem aceitos, sem aprovação automática.

## Equivalência de URLs e contagem documental (Trinity, 23/10/2026)

O inventário impedia repetir um registro idêntico e já comparava SHA de commit
sem distinguir maiúsculas e minúsculas. No entanto, dois links GitHub para o
mesmo arquivo podiam ser escritos com escapes percentuais equivalentes
(ex.: test%61.json e testa.json; caf%C3%A9.json e café.json),
inflando evidence_records. Uma grafia com SHA maiúsculo ou minúsculo na rota
/commit/<sha> também era considerada link diferente.

Após passar pela validação estrutural existente da URL, o inventário
deduplica a identidade pelo caminho decodificado em UTF-8 estrito. Somente o
segmento de SHA completo nas rotas commit/blob é normalizado para minúsculas;
o restante do caminho, inclusive o nome do arquivo (potencialmente sensível a
maiúsculas/minúsculas), permanece intacto. Registros com ambientes ou
resultados diferentes continuam separados, e uma falha continua prevalecendo.
A CLI rejeita a duplicata com saída sanitizada e código 2.

Esta mudança reduz inflação documental. Não consulta GitHub, não verifica
que os dois caminhos existam, não identifica execução independente, não
certifica provedores e não aprova nenhum dos gates #47.


## Referências GitHub com espaços codificados inválidos — Trinity, 23/10/2026

O inventário da versão anterior aceitava `/commit/%20` e
`/blob/main%20bad/docs/example.json` como links de evidência documental
estruturalmente válidos: a validação permitia espaços após `unquote`,
para conservar `%20` em nomes de arquivos, mas aplicava a exceção também
ao segmento `<ref>`. Referências Git não admitem espaços; esses endereços
não identificam um commit/ref válido para a rota.

Agora, **somente nas rotas `commit` e `blob`**, o segmento de referência
recusa whitespace depois de decodificado. O nome de arquivo de um link
`/blob/<sha>/docs/my%20file.json` continua permitido. Regressões
próprias comparam links inválidos de referência e um link válido de arquivo,
sempre sem aprovação automática da alegação `provider_sandbox`.

Esta checagem é exclusivamente estrutural e offline. Não confirma
existência de commit, resultado de CI, acesso à agenda nem integração com
WhatsApp/Meta ou Google. O PR continua exigindo revisão independente;
nenhum gate da matriz #47 é promovido por esta mudança.


## Referências Git com caracteres proibidos — Trinity, 23/10/2026

Mesmo após restringir espaços, o inventário ainda contava URLs como
`/commit/main%5E`, `/blob/topic%3Fbad/docs/test.json` e
`/commit/feature..bad` como evidências estruturais. Os respectivos
segmentos de referência contêm sintaxe inválida para nomes de refs Git,
conforme verificação local de `git check-ref-format` (por exemplo, `^`,
`?`, `..` e `@{`). A correção recusa esses caracteres e terminações
`.lock` ou `.` **apenas no segmento <ref>** das rotas commit/blob.
Nomes de arquivos com espaço codificado continuam permitidos. Essa
rejeição é conservadora e não prova que refs aparentemente válidas existam,
nem que URLs tenham sido acessadas ou que os dez critérios E2E passaram.
É vedado interpretar testes locais da ferramenta como prontidão de provedor.
