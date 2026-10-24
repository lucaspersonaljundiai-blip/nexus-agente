# TRINITY — manifesto de testemunho e decisão E2E (contrato de composição, 2026-10-24)

**Estado inicial: NO-GO. Documento de preparação, não é autorização de teste externo nem resultado de E2E.**

## Objetivo e não duplicação

Unificar a leitura e a adjudicação de evidências de uma *mesma execução fictícia* do NEXUS Dentário, sem substituir validadores existentes:

- [#47](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47): autoridade dos dez critérios G01–G10 e de sua promoção.
- [PR #74](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/74): protocolo de testemunho e pré-voo.
- [PR #75](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/75): sidecar de correlação documental `run_id`, `deployed_sha`, `scenario_id`; V2 vincula os bytes do manifesto por SHA-256. **Não reimplementar.**
- [PR #93](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/93): controle estrito de dez etiquetas declaradas G01–G10. Não autentica provas ou revisores. **Não converter o retorno em aceite.**
- [PR #92](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/92): checklist de pré-voo e modelo dos participantes fictícios.

Os PRs estão em pilhas distintas; o Engenheiro deverá verificar dependências, conflito de esquemas e ordenação antes de qualquer integração. Não presumir que uma ferramenta de uma pilha já está presente na outra.

## Cabeçalho por execução — preenchimento humano obrigatório

| Campo | Situação inicial / regra |
| --- | --- |
| `run_id` | PENDENTE; identificador opaco único da execução, constante entre dez gates |
| `scenario_id` | PENDENTE; cenário dos quatro participantes fictícios (subcenários separados e explicitados) |
| `environment` | PENDENTE; sandbox real identificado sem credenciais; não aceitar “produção” como sandbox |
| `deployed_sha` | PENDENTE; versão realmente implantada confirmada por evidência primária independente, não apenas rótulo no JSON |
| `manifest_sha256` | PENDENTE; digest dos bytes exatos do manifesto, conforme PR #75 V2; integridade não é autenticidade |
| `started_at_utc` / `ended_at_utc` | PENDENTE; timestamps com fuso UTC e sequência temporal verificável |
| `preflight_authorization_ref` | PENDENTE; referência de autorização específica anterior à execução |
| `evidence_custodian` | PENDENTE; responsável pelo armazenamento restrito e retenção |
| `producer` / `independent_reviewer` | PENDENTE; pessoas distintas e identidade validada fora de strings autodeclaradas |
| `review_decision_ref` | PENDENTE; decisão humana posterior, vinculada ao pacote e sua versão |
| `final_decision` | **NO-GO**, até validação completa independente |

Toda referência deve localizar artefato sanitizado, imutável ou versionado, com proveniência, carimbo temporal, ligação com execução e cadeia de custódia. Não registrar tokens, contatos reais ou dados pessoais nos comentários.

## Matriz de dez gates — nenhum pré-aprovado

| Gate | Prova primária esperada no mesmo run_id | Responsável pela coleta | Estado |
| --- | --- | --- | --- |
| G01 | Inbound sandbox autenticado, COMMIT PG, leitura posterior independente e replay sem segundo efeito; HTTP 200 isolado não vale | Skynet | NÃO VALIDADO E2E |
| G02 | Intenção e briefing mínimo fictício correlacionados | Skynet/Morpheus | NÃO VALIDADO E2E |
| G03 | Consulta de disponibilidade Google teste com autorização e janela aprovada | Skynet | NÃO VALIDADO E2E |
| G04 | Oferta e seleção rastreáveis com opção elegível | Skynet/Morpheus | NÃO VALIDADO E2E |
| G05 | Confirmação explícita e revalidação atômica antes do CREATE | Skynet/Morpheus | NÃO VALIDADO E2E |
| G06 | Evento único no calendário de teste, ID sanitizado e prova anti-duplicação/reconciliação | Skynet | NÃO VALIDADO E2E |
| G07 | Saída ao paciente e resumo ao médico **separados**, persistidos e com IDs/recibos Meta vinculados a cada saída | Skynet | NÃO VALIDADO E2E |
| G08 | Remarcação e cancelamento sem incoerência, com antes/depois e limites de cascata | Morpheus | NÃO VALIDADO E2E |
| G09 | Timeout, replay, falha parcial e retomada sem dupla reserva/aviso | Morpheus + Skynet nas integrações | NÃO VALIDADO E2E |
| G10 | Permissões mínimas, LGPD, autorizações e revisão independente | Engenheiro/Analista | NÃO VALIDADO E2E |

Para cada gate preencher: `gate`, `status`, `evidence_ref`, `evidence_digest`, `producer`, `reviewer`, `review_ref`, `run_id`, `scenario_id`, `environment`, `deployed_sha`, `observed_at_utc` e `limitations`. A tabela não define um esquema executável e não altera o contrato de entrada dos PRs #75/#93.

## Ordem segura de adjudicação (proposta para revisão)

1. Confirmar autorização prévia, participantes fictícios, permissões, sandbox, custo zero autorizado e custódia. Falha ou desconhecido: **NO-GO / não executar**.
2. Fixar a versão implantada por registro confiável separado e produzir o manifesto canônico; aplicar a checagem de digest/sidecar V2 **existente** no PR #75.
3. Conferir correspondência `run_id`/`scenario_id`/`environment`/`deployed_sha` e timestamps em **todas** as fontes primárias; divergência ou lacuna: NO-GO.
4. Aplicar o contrato estrutural G01–G10 do PR #93 quando disponível, **sem promover** nenhuma etiqueta para E2E automaticamente.
5. Revisar recibos, persistência, idempotência e mensagens distintas G01/G07 com evidência real de sandbox; atestar cada gate individualmente.
6. Exigir decisão explícita e assinada/registrada por revisor humano independente, vinculada ao digest **da versão exata revisada**. Qualquer edição posterior invalida decisão anterior.
7. Somente a autoridade designada registra o parecer final na #47 com links sanitizados. Sem o conjunto completo: **NO-GO, 0/10 comprovados nesta preparação**.

## Limites, ownership e passagem de bastão

- **Trinity:** coordena a matriz, reconcilia evidências, registra pendências; não autentica provedor apenas por texto.
- **Skynet:** OAuth, PostgreSQL, Meta, Google/Calendar, Render e produção dos registros confiáveis de integrações; nenhuma intervenção pela Trinity.
- **Morpheus:** execução e relatório dos cenários fictícios sob autorização específica; não mover suas branches.
- **Engenheiro:** revisão independente da composição dos PRs #75/#93 e critérios de prova; relatório ao responsável; **Analista:** decisão de prioridade/aceite de negócio.
- Não há aprovação para merge, deploy, alteração de credenciais, mensagens a terceiros, produção ou custos.

## Evidência desta entrega

Apenas este contrato documental novo em branch isolada, sujeito a revisão. Checagem estática de dez gates e placeholders obrigatórios **não equivale a ensaio E2E**. Próximo passo: Engenheiro revisar compatibilidade real entre contratos e nomear um caminho único de adjudicação antes de implementar integração.

## Revisão de interoperabilidade entre os contratos (24/10/2026)

Leitura dos fontes remotos: `trinity_acceptance.py` no PR #62 (blob `f6419cdd2be133a023400438063b9eff2e0a4d6b`), `trinity_witness_correlation.py` no PR #75 (blob `93708b536882841fcc4b1076449cbc3520a31ef7`) e `trinity_e2e_evidence_gate.py` no PR #93 (blob `c2da0f5e8191eb168a3d3423d9e301b2913b99fa`). **Esta é inspeção estática de código, não execução de testes.**

| Aspecto | Contrato observado | Consequência de composição |
| --- | --- | --- |
| `run_id` | PR #75: regex `[a-zA-Z0-9][a-zA-Z0-9_-]{15,63}`; PR #93: qualquer string não vazia, sem padding, idêntica nos dez gates | `run1` é estruturalmente permitido pelo #93, mas incompatível com o #75. Na futura composição exigir o subconjunto mais estrito, sem afrouxar os módulos. |
| `deployed_sha` | PR #75: 40 dígitos hex; PR #93: string não vazia/canônica em PASSOU e comparação sem diferença de caixa; não impõe formato | `deployed_sha=versao-a` passaria no #93 se uniforme, mas deve ser rejeitado pelo #75. Não confundir SHA de Git com versão implantada comprovada. |
| `scenario_id` | PR #75: presente em cada binding e pode variar dentro da mesma execução (retorna contagem de cenários); PR #93: ausente | Manter associação explícita **por registro** com o cenário, não supor um cenário único obrigatório no pacote; cabeçalho identifica plano/conjunto de cenários. |
| `environment` | PR #62: cada registro é `offline_mock` ou `provider_sandbox`; PR #75 sidecar não verifica este campo; PR #93 não o recebe | Validar ambiente de **cada evidência** e reconciliar com o ambiente efetivamente testado por fonte independente. Campo no cabeçalho não basta. |
| Granularidade | PR #62: 0..100 registros e múltiplas evidências por gate; PR #75: binding por índice dos registros; PR #93: exatamente 10 linhas únicas de gate | Os 10 resumos do #93 **não são** os índices de registros do #75. Exigir mapeamento explícito `record_index -> gate -> G01..G10`, sem correspondência fictícia por posição. |
| `status` | PR #62: `passed/failed/not_run`, sempre alegações classificadas; PR #93: `PASSOU/FALHOU/NÃO EXECUTADO` | Não traduzir `passed` do inventário documental diretamente para `PASSOU` do gate; revisão humana e prova primária ainda são obrigatórias. |
| Integridade | #75 V2: SHA-256 dos bytes exatos do manifesto #62; #93: `evidence_digest` por gate sem autenticação de fonte | Digests atendem funções distintas. Não assumir que um equivale ao outro nem que prova assinatura/autenticidade. |

**Critério técnico de integração:** primeiro validar inventário #62; depois índice por registro #75 **com `--require-v2`**; gerar a projeção G01–G10 com mapeamento explícito e testar estrutura #93 **somente depois**. Esta ordem é uma proposta a ser revisada; nenhuma integração foi programada ou executada nesta entrega. Mesmo com três verificadores retornando estrutura válida, **NO-GO até evidência E2E primária, autenticação de proveniência e decisão humana independente**.

**Contraexemplos para futura suíte de integração (não executados):** `run_id=run1` (válido apenas no #93); SHA `versao-a` uniforme (válido apenas no #93); dois registros distintos para um mesmo gate (válidos no #62/#75, exigem agregação antes do #93); `passed` offline sem prova de provedor (não pode virar PASSOU E2E); `environment` misturado sem reconciliação; índices do #75 trocados mantendo cardinalidade (o vínculo por índice sozinho não autentica o significado da evidência).
