# Pacote local consolidado NEXUS v2

## Base e escopo
HEAD `acaf3838587d197a2375dd403acc42fbae29a8c5` da branch `review/nexus-consent-receipts-20261102`, reconsultado via GitHub em03/11/2026 14:01:39UTC. PR202 já incorporada. A cópia local de estudo deriva da base62b86 e dos arquivos relevantes do merge obtidos no SHA exato, não de um clone integral novo.

Controlador e WSGI do Engenheiro permanecem byte a byte iguais à base. Nenhum arquivo publicado, deploy, permissão, credencial, convite ou serviço externo alterado.

## Conteúdo coerente
1. Produto: somente family_reserved_queue.py, family_supervised_host.py e meta_webhook_application.py.
   - Reserva inclui execução/limpeza e libera em finally; host admite uma operação por vez.
   - Recibos válidos assinados/roteados podem persistir enquanto ocupado, sem trabalho Calendar/envio.
   - PARAR normalizado pelo parser existente em texto/botão pode revogar consentimento enquanto ocupado; ACEITO/agenda/admin não ganham essa exceção.
2. Testes existentes: cinco fixtures de teste corrigidas, sem relaxar guards de produto. Mantém testes do Engenheiro e caminho positivo com ACL/clínica sintéticas explícitas.
3. tools/diagnostic.py: consulta manual agregada SELECT-only sobre journal/respostas/recibos, sem IDs ou conteúdo na saída. Não está ligada a endpoint.
4. tests/ e run.py para reprodução offline.

Não inclui recuperação automática de resposta, novo CREATE, aumento de TTL, retenção de telefone nem o protótipo receipt-only standalone que depende de autorização separada. Esse último não é parte do pacote.

## Verificação
`python nexus_integrado/review/post_start_20261103/run.py`

54 testes focais PASS, zero skips, sockets bloqueados. Revisor independente reexecutou54PASS e confirmou que os componentes correspondem às versões já revisadas.

A aplicação dos patches foi verificada sem conflitos na base indicada; hashes Git de todos os oito arquivos modificados da base foram conferidos com a árvore remota.

Cobertura: controle START/STOP e janelas sintéticas; lease em execução, erro, cleanup e shutdown; segundo contato rejeitado antes ingest e retry posterior; recibos durante worker, replay, assinatura/rota/malformed, commit indisponível; PARAR/replay antes do guard e depois de CREATE; diagnóstico sem falsa equivalência accepted/delivered, isolamento de contato/clínica e caso combinado evento aplicado/resposta pendente.

## Limites explícitos
- SQLite traduzido, ACL/autoridade sintéticas e Google/Meta falsos. Não prova PostgreSQL concorrente, Gunicorn ou integração externa. Não certifica suíte geral/CI.
- Segundo contato usa probe no ingest para comprovar admissão, não dois agendamentos completos.
- PréCREATE/PARAR pausa antes do guard real do handoff, não no meio do journal. Guard de consentimento no prewrite real foi inspecionado, não exercitado em PostgreSQL concorrente.
- PARAR não interrompe HTTP já iniciado nem cancela evento aplicado; teste pósCREATE prova zero Meta, não desfaz o POST. Contenção SQL pode continuar exigindo retry.
- Single-flight torna execução parte da capacidade e roda cleanup também no sucesso. Mensagens de trabalho recebem503 transitório enquanto ocupado.
- Sem host após STOP/restart, webhooks ainda podem receber503. Nenhuma rota parada foi aberta.
- Aplicado sem confirmação pode permanecer pendente. Diagnóstico é snapshot de registros, não nova consulta Google/aparelho nem autorização de reenvio. Queued pode ser transitório.
- Diagnóstico só deve usar conexão/clínica verificadas em transação somente-leitura; ACL ausente é indisponibilidade, não zero.

## Revisão apenas
Esta proposta está limitada a revisão de código. Não autoriza merge, deploy, novas permissões, gastos, mensagens reais ou execução de CI. Commit marcado [skip ci]; testes informados acima são locais, não resultado GitHub Actions.
