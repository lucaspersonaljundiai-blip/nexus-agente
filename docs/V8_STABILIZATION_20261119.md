# NEXUS V8 — checkpoint de estabilização, 19/11/2026

## Base preservada

O ponto de partida é o commit publicado `b547111a4c66cf3464c1a36d64350ae68b4c7efe`.
Receptor e terminal privado do Render foram conferidos nesse SHA. A PR #302
contém uma implementação divergente e não foi usada como base desta alteração.

O código publicado já possui aceite médico para o teste solo e persistência
PostgreSQL. Seus módulos são `v8_live_voice.py`, `v8_review_audio.py` e
`v8_solo_medical_approval.py`, ligados ao fluxo V7. Não se deve inferir ausência
dessas funções apenas do texto antigo da PR #302.

## Diagnóstico executado no terminal existente, sem envio

- Nenhum processo de atendimento foi encontrado no worker; seu comando principal
  mantém um terminal disponível. A configuração de rodada e as flags de ativação
  do piloto não estavam carregadas.
- As seis execuções mais recentes estavam CLOSED, com relay desabilitado.
  Havia zero leases ativos e nenhuma reserva nessas seis execuções.
- A credencial Meta armazenada era USER, do aplicativo correto NEXUS V6 Teste
  Isolado. O debugger autenticado pelo aplicativo retornou `is_valid=false`,
  erro 190/subcode 463: expiração em 19/11 às 05h00 UTC (02h00 Brasília).
- Essa expiração atual não explica automaticamente a recusa 131005 registrada
  às 22h44 de 18/11, quando a credencial ainda não havia expirado.
- O usuário de sistema existente não possui todos os vínculos necessários ao
  aplicativo V6 e à conta WhatsApp. Atribuições mínimas ficaram preparadas na UI,
  sem salvar, porque o controle de navegador exige confirmação no momento de
  ampliar acesso sensível. Não foi criada credencial de serviço.
- O vínculo Google foi renovado uma única vez pelo módulo original de refresh,
  com resultado `V6_REFRESH_STORED_VERIFIED_NO_CREATE`. O preflight posterior
  retornou `V6_ACCESS_READY_CREATE_STILL_CLOSED`. CREATE e refresh permanecem
  desautorizados, a política não está pausada nem revogada e há zero locks.

Nenhum segredo, telefone de paciente, corpo de mensagem, DSN ou token aparece
neste registro. Nenhum envio WhatsApp ou criação de evento ocorreu no diagnóstico.

## Complemento de briefing preparado

O módulo `scripts/v8_solo_briefing.py` e sua migration incremental adicionam:

- vínculo do resumo à mesma oferta, aceite médico, reserva confirmada e recibo;
- três campos clínicos, com modalidade PREVIEW distinta de SCHEDULED;
- registro explícito NOT_SCHEDULED quando não existe executor para a janela;
- tentativa persistida antes de SEND, sem repetição automática de incerteza;
- confirmação de entrega separada de aceitação da API;
- retenção do callback verificado recebido antes da resposta do POST;
- exclusividade do identificador de mensagem entre prévia e briefing agendado.

O adaptador `active_runtime_readback` usa apenas a reconciliação GET do evento
existente dentro da janela já autorizada. Não reabre CREATE depois de STOP.

## Limites e continuação

Este checkpoint não publica uma nova versão no Render. O complemento ainda
precisa ser ligado ao fluxo, ao receptor de status e a um executor de notificação
do worker existente. Não afirmar que o briefing automático foi entregue.

Os 11 testes unitários do complemento passaram localmente. Os oito cenários
PostgreSQL dependem de um banco descartável chamado `v7_disposable`; o workflow
específico foi adicionado para executá-los sem acessar os bancos reais.

A execução GitHub Actions 44499097486, no commit
`6f1f50da17c92ca6acc18d2fe8acce9c55da80e4`, terminou com `failure` antes de
iniciar qualquer etapa: o job não recebeu runner e a lista de steps está vazia.
Os logs não estavam disponíveis; o conector não permite ler a URL da anotação e
o navegador não possui sessão GitHub autenticada. O motivo não foi confirmado.
Não atribuir a falha ao código ou a cobrança sem evidência. Os oito testes de
banco continuam sem execução comprovada. Não houve repetição do workflow.

Execução: https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/44499097486

A próxima ação externa é concluir o acesso de serviço no app correto após a
confirmação exigida pela ferramenta, atualizar somente o segredo correspondente
e verificar uma resposta simples antes de testar áudio. Preservar o SHA publicado
ao atualizar configuração; não usar deploy do HEAD antigo por engano.
