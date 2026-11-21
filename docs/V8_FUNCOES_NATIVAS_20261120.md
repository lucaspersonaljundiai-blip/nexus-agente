# NEXUS — cancelamento, remarcação e resumo profissional nativos

**Estado em 21/11/2026, horário de Brasília:** Lucas autorizou a transferência do pacote ao terminal privado do Render e os 20 testes no banco descartável; em seguida pediu usar o Codex. O pacote foi conferido e a alternativa local foi executada até a inicialização do PostgreSQL, mas o ambiente recusou a criação do socket. A alternativa pelo GitHub Actions foi publicada e disparada; terminou com falha antes de receber executor ou iniciar qualquer etapa. Os 20 testes permanecem pendentes. Esta etapa não colocou as funções novas em uso no Render.

## Entrega preparada

O cancelamento de uma reserva V8 abre uma revisão e exige uma nova confirmação do paciente. A remarcação apresenta até três opções completas de data e hora, exige seleção, confirmação do paciente e aprovação profissional distintas. A aprovação que criou a reserva não autoriza uma alteração posterior.

O resumo profissional usa os dados confirmados do questionário — motivo, primeira consulta/retorno e exames — e a imagem aprovada da NIA. A fila distingue prévia e resumo de T−10 minutos; a integração automática desta versão registra o resumo agendado. A API de prévia permanece separada, sem disparo automático. O resumo agendado só recebe estado PENDING com cobertura explícita do dispatcher até seu vencimento; sem isso, fica NOT_SCHEDULED. A janela do destinatário profissional é verificada independentemente.

As mensagens novas levam a imagem da NIA e têm validação canônica no transporte. O envio exige uma nova conferência de autorização depois das verificações de linha e mídia. O estado ACCEPTED não é apresentado como prova de entrega; callbacks autenticados registram DELIVERED/FAILED.

O histórico BOOKED original, seu claim e os três eventos que o autorizaram são preservados. Uma projeção separada representa o horário vigente ou o cancelamento. Consultas de status usam essa projeção mesmo quando novas alterações estão desligadas. A sessão protegida `v8s-solo-20261119-a` permanece excluída das funções novas.

## Casos corrigidos durante a revisão

- Respostas Calendar com JSON duplicado ou metadados incompatíveis não comprovam uma alteração.
- A perda da autorização durante PATCH/DELETE produz resultado incerto; não provoca nova escrita automática.
- DELETE com resultado incerto ou ausência posterior do evento não é convertido em cancelamento comprovado.
- PATCH incerto admite somente reconciliação por leitura do evento, intervalo e fingerprint da própria operação.
- CREATE e remarcação compartilham exclusão pelo calendário externo, inclusive para profissionais/unidades diferentes que usem o mesmo recurso.
- Uma nova alteração pendente impede envio de resultado ou resumo referente a uma revisão anterior. O lock por reserva permanece adquirido até o envio e registro do resultado.
- Pedidos autenticados de cancelar/remarcar antes do BOOKED interrompem a escolha anterior de forma persistente. Retomar exige nova oferta e novas ações; não reutiliza a aprovação antiga no próximo ciclo.
- Recibos tardios de reservas autorizadas anteriores continuam sendo processados, com efeitos desligados e leitura habilitada. Um recibo não prolonga a janela do paciente.

## Evidência disponível

A rodada local completa executou **703 casos: 609 passaram, 94 foram ignorados por ausência de DSN PostgreSQL, zero falhas e zero erros**. A descoberta inclui classes importadas que podem ser executadas mais de uma vez; esses números descrevem execuções, não casos únicos. Os SKIPs não são aprovação de testes de banco.

O gate nativo preparado contém **20 casos PostgreSQL sequenciais**: 6 de origem histórica, 8 de briefing e 6 de cancelamento/remarcação. Usa somente `v7_disposable`, roles já existentes, inboxes assinadas, questionário TEXT e promoção FRESH_INTAKE reais. Não chama Calendar/Meta nem fabrica ancestralidade V7.

O pacote exige o baseline implantado `bd59c891ba2e45312d3ff4f35720a52768a1789f`, verifica cada arquivo por hash e executa em diretório temporário isolado. SHA256 do pacote congelado: `bb3ae60f6b89c89dd57886edb08150401dc132de86a3d8865ed3e263569da6b3`.

Registros anteriores: `docs/evidence/v8_native_local_gate_20261120.json` e `docs/evidence/v8_native_pg_blocked_20261120.json`. A retomada autorizada está registrada em `docs/evidence/v8_native_pg_preflight_20261121.json` e `docs/evidence/v8_native_pg_access_20261121.json`.

## Retomada autorizada — 21/11/2026

Lucas respondeu **“Sim”** à autorização específica para enviar o pacote de código e testes do Nexus ao terminal privado do serviço no Render e executar os 20 casos exclusivamente em `v7_disposable`. Essa autorização permanece válida; não é necessário solicitá-la novamente para a mesma ação e o mesmo destino.

A conferência independente comparou **57 arquivos de código, testes e migrações** com os hashes do manifesto congelado e com os blobs da versão candidata `390874afc2f8d52d592b0c692cd0ef05e9419129`: todos correspondem, sem divergências. O pacote e o manifesto conservaram seus SHA-256 originais. Os dois serviços continuam LIVE no baseline `bd59c891ba2e45312d3ff4f35720a52768a1789f`, com implantação automática desligada.

O navegador desta retomada não conservou a aba autenticada. Abrir o endereço do mesmo terminal privado redirecionou para o login do Render. A alternativa pelo navegador conectado informou que não havia contexto de navegador disponível; a conexão Render instalada permite consultas, mas não oferece execução genérica no terminal. A solicitação de autenticação ficou aguardando interação e foi interrompida após 191 segundos sem confirmar o acesso. Isso não comprova rejeição de senha ou falha da conta.

**Nesta retomada: nenhum pacote enviado e zero dos 20 testes PostgreSQL executados.** O banco operacional, as permissões e as configurações dos serviços não foram alterados. O pacote preparado permanece disponível para retomar após recuperar o acesso.

## Bloqueio anterior — registro histórico

A revisão automática de aprovação rejeitou o primeiro envio do pacote de código privado ao Render Web Shell por não reconhecer autorização explícita do usuário para transferir esse código para esse destino. Somente uma pasta temporária privada e um arquivo vazio foram criados. Nenhum payload foi colado, nenhum teste PostgreSQL foi executado e não houve migração, alteração de role ou deploy.

A alternativa local foi pesquisada e tentada pelo gerenciador de pacotes oficial do sistema. O ambiente não contém PostgreSQL/psycopg; a instalação não pôde adquirir o lock de dpkg e a tentativa de obter pacotes sem instalação não encontrou os pacotes no catálogo disponível. Nenhuma proteção foi relaxada e nenhum novo caminho de envio ao Render foi tentado.

## Alternativa no ambiente de código — 21/11/2026

Após o pedido **“Use o códex”**, a preparação continuou no ambiente de código. Foi localizada uma distribuição binária do PostgreSQL que dispensa instalação administrativa: `pgserver==0.1.4`, com PostgreSQL 16.2. O wheel foi comparado com o SHA-256 oficial e instalado em ambiente Python separado, junto do mesmo driver fixado pelo projeto, `psycopg[binary]==3.3.6`.

O novo runner `scripts/v8_native_pg_local_gate.py` preserva os 58 arquivos do manifesto (57 fontes e o runner congelado), exige um diretório de laboratório novo, limpa as variáveis de subprocesso e desativa TCP. A inicialização do cluster terminou, mas o PostgreSQL recusou criar o socket Unix com **`Operation not permitted`**. Não foi aberta conexão SQL e nenhum dos 20 testes chegou a iniciar. A conferência posterior com `pg_ctl status` retornou código 3, confirmando que não havia servidor em execução.

Dois testes de falhas passaram para o encerramento do runner: recuperar o processo quando a confirmação de partida excede o prazo e registrar a incerteza quando o encerramento e sua verificação também excedem o prazo. Esses dois testes não substituem os 20 casos PostgreSQL da aplicação. Evidência: `docs/evidence/v8_native_pg_codex_20261121.json`.

A alternativa usa `.github/workflows/v8-native-postgres.yml`, no GitHub Actions do próprio repositório. A execução limita-se à branch atual, aos caminhos explícitos, a oito minutos e ao mesmo pacote congelado. O executor foi preparado para criar seu próprio cluster e usuários locais sem superusuário; não recebe credenciais operacionais nem acessa Render, WhatsApp ou Calendar. O relatório identifica GitHub Actions separadamente do ambiente de código local.

O commit `5258898af14ae338c498370fecba3eb23a666254` disparou a [rodada 44903971996](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/44903971996). O job `136845536102` terminou com `failure`, `runner_id=0`, nome do executor vazio e **nenhuma etapa executada**, entre 09h27min15s e 09h27min18s de Brasília. Portanto não houve teste nem provisionamento de banco no GitHub Actions. A interface disponível não retornou a causa da indisponibilidade; não foi atribuída a cobrança, permissão ou defeito do código sem evidência. O job anterior de briefing apresentava a mesma ausência de etapas. Não foi solicitado reenvio idêntico.

Referências para reprodução: [pgserver 0.1.4](https://pypi.org/project/pgserver/0.1.4/) e [configuração de conexão PostgreSQL](https://www.postgresql.org/docs/16/runtime-config-connection.html). Manifesto de dependências: `docs/evidence/v8_native_pg_local_dependencies_20261121.json`.

## Verificação de 21/11/2026 — sessão expirada e acesso preservado

A consulta somente leitura dos logs do worker `srv-dbrclc56e07s73b94ceg` retornou `V8_SESSION_EXPIRED` repetidamente entre 14h00 e 14h11 UTC (11h00–11h11 de Brasília), na instância `nkwhj`. Exemplos: IDs de log `828e3b50-f1b9-49cc-aceb-dc5c0cc2937d` (14h00:36 UTC) e `2ecaf054-6e6d-4d65-9a04-fa1616afcf7b` (14h11:58 UTC). O código publicado contém `EXPIRED` como fase terminal do teste. Esses logs indicam expiração, mas **não substituem leitura SQL da fase atual**.

O conector PostgreSQL do Render recusou uma consulta externa somente leitura porque o banco `dpg-dbqggalbedkc73dhkn30-a` mantém a lista de IPs permitidos vazia. Essa proteção foi mantida sem alterações. As duas implantações ainda constam `LIVE` no baseline `bd59c891ba2e45312d3ff4f35720a52768a1789f`. Nenhum dos 20 testes PostgreSQL da entrega nativa foi executado nesta verificação.

**Efeito na próxima migração:** `scripts/v8_apply_native_workflows.py` chama `v8_apply_intake_mode._protected`, cujo baseline atual exige `NEEDS_REOFFER` para a sessão de 20/11. Se o banco confirmou a fase `EXPIRED`, esse gate deve ser ajustado **em revisão separada e testada**, sem alterar a sessão antiga `BOOKED`, reconstruir mensagens ou flexibilizar as comparações de hashes. Primeiro confirmar a fase por acesso interno autorizado, depois revisar somente a condição esperada, executar os 20 testes em banco descartável e só então considerar `PLAN` ou `APPLY`. Não reaplicar migrações existentes nem abrir o banco à internet.

## Próxima etapa concreta

Recuperar um executor autorizado. A rota já autorizada é concluir o login do terminal do Render: observar se a pasta temporária anterior ainda existe, conferir o baseline, completar o envio, validar os hashes e executar os 20 testes exclusivamente em `v7_disposable`. A alternativa pelo GitHub Actions só deve ser repetida após resolver a ausência de executor. Registrar o resultado e seu ambiente antes de instalar ou ativar as funções novas. A autorização de transferência ao Render já está registrada; a pendência atual é acesso de execução.

O runner `scripts/v8_apply_native_workflows.py` também está preparado e testado localmente: PLAN somente leitura por padrão, duas migrações fixadas por hash, um único commit, preservação integral de 12 tabelas existentes e somente dois SELECTs adicionais para roteamento de recibos. Ainda não foi executado no banco.

Antes de uma instalação operacional posterior, conferir novamente os prazos e o estado da sessão de teste. O consentimento Calendar registrado até 21/11 às 08h07 de Brasília já venceu; o prazo distinto da sessão promovida é 09h24min38s. O runner atualmente espera `NEEDS_REOFFER`. Se a expiração legítima já tiver sido persistida como `EXPIRED`, revisar esse baseline com evidência, preservando o histórico. Esses prazos não impedem o gate descartável, que usa fixtures novas; não justificam renovar a sessão ou o consentimento para executar os testes.

O modo de voz e a integração GeraMaker continuam adiados conforme a orientação de Lucas. Não há novos serviços pagos, alterações de firewall ou ampliação de privilégios do banco operacional nesta etapa.
