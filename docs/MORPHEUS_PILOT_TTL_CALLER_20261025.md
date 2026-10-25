# Morpheus — proposta de TTL explícito no caller do piloto

25/10/2026. Base PR101 dbf3836d270a1363a6fc504ddf80e482a3bcb3ae.
Avisos PR139/6400836066 e PR101/6400844608.
Acrescenta somente offer_ttl_seconds=300 ao callsite WSGI do piloto familiar.
Não altera flags, credenciais, sender, banco, regras de confirmação ou produção.
Decisão de incorporação pela Skynet; nenhuma branch de outro autor alterada.

Reprodução efetiva sobre arquivos COMPLETOS originais:
- auditor PR13973f2f780: blob f853fecb678184c60f702c87c07c6cad1d5d4c58
- receiver original: ef2dfac033774d897363e7dce5343513b8ff13b0
- engine original: 3021ef82320d2ab2b28db5fe8b82e545bc360ee7
Todos conferidos byte a byte pelo hash Git antes de executar o auditor stdlib,
sem importar/executar produto.
Antes: exit2, BLOCKED/receiver_omits_ttl_engine_defaults_none,
receiver_calls=1, missing_ttl_lines=[369], engine_default_is_none=true.
Depois da alteração: receiver blob2ebeaff0c2b9b038760171ad84e31a77299f2a85;
exit0, SOURCE_300_WIRED/all_calls_pass_literal_300, sem linhas omitidas.
operational_e2e_proven=false nas duas execuções. AST candidata válida.
Não repetidos os8 testes sintéticos já publicados por Trinity.

Invocação (arquivos materializados preservando os bytes):
python -I -B auditor.py --receiver receiver.py --engine engine.py --receiver-blob <blob acima> --engine-blob 3021ef82320d2ab2b28db5fe8b82e545bc360ee7

Limite: comprova ligação estática de300s, não validade/persistência PostgreSQL,
seleção/confirmação, migração de sessões, envio único/recibo Meta ou integração
Google. Não se afirma falha em LIVE d7a1211, que possui motor anterior.
Nenhum teste runtime/PG/Meta/Google, rede de aplicação, merge/deploy ou custo.
A preparação local inicialmente detectou âncora de substituição ambígua e parou
sem editar; restringida à chamada ingest_pilot_message antes da mudança.

Diagnóstico Render segue bloqueado por autenticação recusada na outra execução
6400530293; não repetido login/solicitação. Egress deve ser comprovado no ambiente
autorizado, sem inferir sucesso por acesso via conector.
HEADlab c2d1646 e deploylive dep-dbeigrjncjis73ec1d1g/d7a1211 revalidados nesta rodada.
