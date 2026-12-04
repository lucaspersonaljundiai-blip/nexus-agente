# V8 — migração incremental: candidato #343 (bloqueado para produção)

O procedimento não autoriza merge, deploy, alteração do Render ou banco operacional. Nenhuma credencial deve ir ao GitHub. O aplicador nativo mantém interlock explícito: `--incremental --apply` somente com `--disposable`. O PLAN é read-only, e não prova o APPLY.

## Rotas de atualização

- Reservas: comparar a fonte anterior (SHA-256 cc844edc9c2d85385283747b894da41dca4d0bd8b2bafccc7ae77367aecbe774) com a atual (60387b0764f54b5bd448c93a48c7c762fb0ec3a5e37aafbcfbc3d268b81beca8). O arquivo incremental precisa ser exatamente o sufixo verificado. Não reaplicar o bootstrap nativo em um esquema já instalado.
- Mailbox: o aplicador atual tem DDL aditiva, backfill de recibos e revisão de CAPPED; sua reexecução deve ser ensaiada sobre a versão anterior populada e verificar ACL, preservação e schema_ready. Isso não autoriza acionar a flag operacional automaticamente.
- Se o esquema real estiver em outra revisão, parcial ou já atualizado, parar e inventariar read-only. Não adivinhar o ponto de partida.

## Gate de release (todos pendentes até evidência)

1. Identificar SHAs reais dos serviços e inventário de catálogo read-only. Não imprimir PII, DSN, valores de variáveis ou SQL contendo dados.
2. CI obrigatório integral do SHA, ensaio PostgreSQL de migração incremental e veredito independente do Claude para o mesmo SHA. Validar os checks congelados, concorrência, origem histórica e recuperação de ACK.
3. Backup consistente com restauração ensaiada, definição de janela, drenagem e pausa confirmada dos escritores (worker, webhook e outras rotas). Confirmar plano de retorno do código e do esquema, sem apagar reservas.
4. PLAN incremental, comparação de inventário com estado esperado e confirmação do proprietário. Qualquer divergência bloqueia.
5. Somente após nova autorização e liberação separadamente revisada do interlock: execução pela conexão privada do proprietário. Não usar shell público, nem CI contra produção. Após commit, ler de volta catálogo/ACL/contagens/hashes, confirmar guards dos serviços e só então reiniciar o processamento.
6. Se falhar antes do commit, rollback da transação. Se o commit ficar incerto, não repetir: parar e reconciliar por leitura. Depois do commit e antes de liberar efeitos, preferir rollback coordenado via backup ou forward-fix revisado. Após reutilizar um slot, restaurar a antiga unicidade global pode falhar ou destruir histórico; nunca deletar registros para forçar rollback.

Não confundir ensaio sintético com dados históricos reais. A inspeção real deve ser autorizada, somente leitura, no ambiente privado; sem publicar registros de pacientes.
