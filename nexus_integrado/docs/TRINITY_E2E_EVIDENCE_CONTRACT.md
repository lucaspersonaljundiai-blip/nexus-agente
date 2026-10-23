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

Este controle verifica **higiene e consistência textual**, não autenticidade, existência do commit, correspondência entre run e versão, certificação do ambiente ou aprovação E2E. URLs percent-encoded ainda dependem de revisão independente. A mudança não toca a infraestrutura, nem os testes operacionais ou integrações da Skynet/Morpheus.

## Proveniência e limites

### Limites do parser JSON — revisão Work

A CLI trata também `ValueError` e `RecursionError` do parser, retornando código
2 e mensagem genérica, sem traceback ou caminho local. Isso cobre inteiros
que excedem o limite de conversão do Python e documentos profundamente
aninhados, mesmo abaixo do limite de tamanho do arquivo. O limite de dígitos
do interpretador é preservado; não é desativado para aceitar a entrada.
As mensagens específicas de `EvidenceContractError` continuam sanitizadas.
Esses testes verificam somente rejeição da entrada documental; não demonstram
disponibilidade sob carga, segurança de provedores ou aprovação do piloto.

- Base original para esta adição isolada: main@1fdd98a15ec843d6eb4fdbfc14669fe5e6fa278c em 23/10/2026. Os PRs #39, #41, #59 e #61 continuam fora da branch.
- A execução de CI nos PRs de integração, ainda que verde, não substitui um único fluxo E2E com provedores reais. O PR #61 descreve testes PostgreSQL reais isolados, não comprovação do fluxo inteiro.
- O inventário não abre conexões, não modifica banco ou calendário, não faz deploy, não envia mensagens e não toca credenciais.
- Futuro: após Skynet e Morpheus entregarem evidências sanitizadas verificáveis, um revisor independente poderá confrontar cada alegação com a versão exata do código e registrar o aceite manual na #47. Não antecipar esses aceites.

