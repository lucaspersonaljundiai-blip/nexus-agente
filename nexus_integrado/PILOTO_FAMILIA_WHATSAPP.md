# NEXUS — piloto familiar via WhatsApp (clínica fictícia)

## Objetivo
Quatro pacientes fictícios (pai, esposa, mãe, irmã) e um médico fictício,
cada um em seu WhatsApp. Os pacientes disputam horários de uma agenda
compartilhada; o médico consulta a agenda e o briefing de três campos.
**Não cria consultas reais, não mexe na Agenda Google e não usa IA paga.**

## Status
- Envio real de mensagem única para operador: comprovado em 2026-10-22.
- Cadastro do dono pelo WhatsApp: código publicado, aguardando evento real.
- Smoke offline no Render: **passou** em 2026-10-22 com quatro pacientes e médico.
- Fluxo Postgres e sender one-shot: código presente, **não habilitado** para participantes.
- Teste de familiares no WhatsApp: ainda pendente.
- Respostas automáticas para pacientes reais: **desligadas**.

## Cadastro por WhatsApp do proprietário
Usar somente a mesma conversa com o número de teste Meta onde recebeu
`NEXUS TESTE OK`. NÃO enviar contatos nesta conversa do ChatGPT.
O webhook verifica assinatura Meta e exige o remetente já autorizado.

Primeiro comando de verificação (sem dados pessoais):
`NEXUS PARTICIPANTES`

Depois enviar um comando de cada vez, com o telefone no padrão 55+DDD+numero,
todos os dígitos juntos, sem +, espaços nem traços:
- `NEXUS CADASTRAR PAI 55DDDNÚMERO`
- `NEXUS CADASTRAR ESPOSA 55DDDNÚMERO`
- `NEXUS CADASTRAR MAE 55DDDNÚMERO`
- `NEXUS CADASTRAR IRMA 55DDDNÚMERO`
- `NEXUS CADASTRAR MEDICO 55DDDNÚMERO`

Esses comandos são textos. Compartilhamento de cartão de contato/vCard
**ainda não está implementado**. O serviço grava HMAC do telefone, não o número
em texto aberto, e retorna ACK 200 sem enviar confirmação automática.
O operador confere no Render o evento de log com role, sem número.
Repetições do mesmo evento não duplicam cadastros.

## Limite Meta (validar no painel)
O número de teste Cloud API costuma permitir até cinco destinatários
verificados; o proprietário já ocupa uma posição. Para testar os cinco
participantes diferentes, após concluir os cadastros será preciso verificar
a lista de destinatários, possivelmente substituindo o proprietário, ou usar
outro número apropriado. Cada familiar deve aceitar a participação.

## Fluxo de paciente (somente quando ativado)
1. Após cadastro pelo operador, validação de destinatário na Meta e
   orientação prévia da família, **cada participante envia `ACEITO`
   espontaneamente**. O sistema não envia convites a pessoas que ainda não
   consentiram e não envia nenhuma mensagem a quem digitou `PARAR`.
2. Antes da abertura, o NEXUS avisa que a agenda ainda está fechada.
   Na hora anunciada, o participante envia `NEXUS PILOTO`.
3. Escolher motivo fictício (1/2/3).
4. Escolher primeira consulta/retorno (1/2).
5. Indicar exames (1/2/3) e tipo fictício se sim.
6. Escolher opção da agenda e depois escrever `CONFIRMAR`.
7. Se outra pessoa reservou primeiro, buscar outro horário.
8. Ao completar exatamente cinco minutos, nenhuma confirmação adicional
   poderá criar reserva; o relógio usado é o do PostgreSQL.

## Experiência do médico e prontuário opcional (requisito aprovado)
Na área médica do aplicativo, além de AGENDA, RESUMO e briefing do paciente,
haverá uma aba **Prontuário**. É opcional: não atrasa o agendamento.
Durante o piloto, somente notas 100% fictícias em um painel local
autenticado; **não** inserir notas clínicas reais no WhatsApp nem enviar
dados clínicos em anúncios. O conteúdo do prontuário não entra no briefing
de três campos, no relatório técnico ou no agente de patrocínios.
A aba de demonstração está no `painel_briefing_local.html` e usa a rota
`/api/prontuario` do servidor local, sem publicar na internet.
Antes do uso real, exigir autenticação médica específica, criptografia,
auditoria de versões, controles LGPD e revisão normativa.
A interface será mobile-first: acesso rápido à agenda, paciente, briefing,
histórico e prontuário em abas legíveis no celular.

## Janela e relatório
O operador define uma abertura; a agenda fictícia só aceita agendamentos
durante os cinco minutos seguintes. **CONFIRMAR** fora do prazo é recusado,
mesmo que a seleção tenha ocorrido anteriormente. O relatório de encerramento
separa participantes que conseguiram reservar, vagas livres e métricas
técnicas observadas, com lacunas expressas caso algo não tenha sido medido.

## Fluxo de médico (somente quando ativado)
Após confirmar consentimento com `ACEITO`, enviar `AGENDA` ou `RESUMO`.
A visão é apenas leitura e usa nomes de papéis fictícios. Nenhum prontuário
real é usado.

## Controles
`NEXUS_META_FAMILY_CONTACTS_ENABLED=1`: permite **somente cadastro pelo dono**.
`NEXUS_META_FAMILY_PILOT_ENABLED=0`: desliga conversa dos participantes.
`NEXUS_META_FAMILY_PILOT_SEND_ENABLED=0`: desliga resposta pelo WhatsApp.
`NEXUS_META_FAMILY_SEND_APPROVED=0`: exige uma segunda autorização.

Somente após cadastro, consentimento, verificação no painel Meta, revisão
de duplicidade e confirmação do operador habilitar o piloto. Nunca ativar
atendimento a pacientes reais nem cobranças/IA paga neste teste.

## Pontos pendentes antes do teste externo
- Confirmar no Render o primeiro comando `NEXUS PARTICIPANTES`.
- Cadastrar os cinco números pelo WhatsApp (sem compartilhar no ChatGPT).
- Verificar/autorizar destinatários de teste no painel Meta. A Meta
  restringe o número de teste a cinco destinatários; se o número do
  proprietário ocupar uma sexta vaga, será preciso liberar/substituir
  essa vaga ou escolher outro canal de teste antes da rodada conjunta.
- Confirmar que a família foi avisada do horário e enviará `ACEITO`
  voluntariamente, antes de testar as respostas.
- Validar mensagens e sessões reais persistidas no Postgres em regime de teste.
- Testar envio de resposta por participante com uma única tentativa por evento.
- Confirmar no celular do médico o resumo e no dos quatro participantes
  o resultado de cada agendamento fictício.

## Observações
O diagnóstico de liveness do Render não prova agendamentos ou entrega.
O smoke offline que passou comprova apenas as regras em memória.
Os fluxos reais de Postgres ainda precisam de validação com os eventos Meta.
A senha temporária da API Meta pode expirar; se expirar, atualizar
somente no Render, nunca enviá-la por chat ou documento.
