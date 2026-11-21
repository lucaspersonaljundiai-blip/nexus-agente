# NEXUS — cancelamento, remarcação e resumo profissional nativos

**Estado em 20/11/2026, horário de Brasília:** implementação e revisão local concluídas; validação PostgreSQL pendente por bloqueio de aprovação automática. Esta etapa não colocou as funções novas em uso no Render.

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

Registros: `docs/evidence/v8_native_local_gate_20261120.json` e `docs/evidence/v8_native_pg_blocked_20261120.json`.

## Bloqueio observado

A revisão automática de aprovação rejeitou o primeiro envio do pacote de código privado ao Render Web Shell por não reconhecer autorização explícita do usuário para transferir esse código para esse destino. Somente uma pasta temporária privada e um arquivo vazio foram criados. Nenhum payload foi colado, nenhum teste PostgreSQL foi executado e não houve migração, alteração de role ou deploy.

A alternativa local foi pesquisada e tentada pelo gerenciador de pacotes oficial do sistema. O ambiente não contém PostgreSQL/psycopg; a instalação não pôde adquirir o lock de dpkg e a tentativa de obter pacotes sem instalação não encontrou os pacotes no catálogo disponível. Nenhuma proteção foi relaxada e nenhum novo caminho de envio ao Render foi tentado.

## Próxima etapa concreta

Obter autorização explícita para transferir o pacote de código e testes do Nexus ao terminal privado do serviço Nexus no Render, exclusivamente para o gate no banco descartável `v7_disposable`. Após essa autorização, executar o pacote congelado, corrigir qualquer falha real encontrada e registrar o resultado antes de instalar ou ativar as funções novas.

O runner `scripts/v8_apply_native_workflows.py` também está preparado e testado localmente: PLAN somente leitura por padrão, duas migrações fixadas por hash, um único commit, preservação integral de 12 tabelas existentes e somente dois SELECTs adicionais para roteamento de recibos. Ainda não foi executado no banco.

O modo de voz e a integração GeraMaker continuam adiados conforme a orientação de Lucas. Não há novos serviços pagos, alterações de firewall ou ampliação de privilégios do banco operacional nesta etapa.
