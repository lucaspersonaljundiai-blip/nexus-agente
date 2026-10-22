# NEXUS — piloto controlado de WhatsApp (22/10/2026)

## Escopo e estado comprovado

- Aplicação: `nexus-whatsapp-webhook-probe`, hospedada no Render e vinculada à branch `feature/nexus-meta-webhook-http-probe-20261021`.
- Banco: `nexus-whatsapp-test-inbox` (PostgreSQL de teste, gratuito, expiração indicada para 21/11/2026).
- Envio `NEXUS TESTE OK`: API Meta registrou aceite, e o operador confirmou recebimento no aparelho.
- Auditoria do PostgreSQL: 1 status `sent`, 1 `delivered`, 0 `failed`, 8 eventos de entrada registrados. Essas contagens não correlacionam de forma independente cada evento à mensagem específica.
- O fluxo familiar já existe no código e usa somente agendamentos fictícios. Nenhum agendamento Google real e nenhum atendimento a pacientes reais deve ser habilitado.
- Última auditoria de pré-ativação: recepção do piloto e **envio de respostas exclusivamente ao papel `PAI`** estavam habilitados por variáveis de ambiente. Outros papéis não estão aprovados para envio por `family_pilot_send_once.py`.
- Não há comprovação, nos logs pesquisados neste diagnóstico, de um fluxo fictício completo `NEXUS PILOTO` → questionário → vaga → `CONFIRMAR` com resposta enviada.
- Todos os deploys são manuais; não publicar alterações extras sem validação.

## Proteções que devem permanecer ativas

1. Confirmar assinatura HMAC-SHA256 da Meta e vínculo ao **número temporário de teste** antes de processar qualquer evento.
2. Testadores são cadastrados individualmente pelo operador autenticado; cadastro não equivale a consentimento. O participante precisa enviar `ACEITO` por conta própria. `PARAR` revoga o consentimento e impede novas respostas enfileiradas.
3. Mensagens fictícias aceitas somente dos participantes cadastrados, dentro da janela de cinco minutos definida pelo operador. O médico de teste é somente leitura.
4. Banco deve confirmar o registro do evento antes do HTTP 200. Envio não pode ser repetido em caso de status incerto; todo envio exige claim único persistido antes da chamada à Meta.
5. Não permitir pacientes reais, envio em massa, disparos de convite sem consentimento, criação de agendas reais nem uso de IA paga.

## Sequência para executar quando os participantes estiverem prontos

**Preparação — sem disparos automáticos**

- Identificar o número pessoal do operador já autorizado no Render e manter o telefone temporário da Meta na configuração de teste.
- Confirmar com cada participante, fora do robô, o convite voluntário e a autorização para receber mensagens de teste. Conferir se cada número consta da lista de destinatários permitidos na área de testes da Meta.
- Usar apenas os comandos abaixo, enviados *pelo operador autorizado* para o número temporário de teste, quando necessário. Substituir `55DDDNUMERO` pelo telefone do voluntário e nunca publicar o telefone em logs ou GitHub.
- `NEXUS PARTICIPANTES` — consulta administrativa; por desenho do código, não garante resposta no próprio WhatsApp.
- `NEXUS CADASTRAR PAI 55DDDNUMERO`
- `NEXUS CADASTRAR ESPOSA 55DDDNUMERO`
- `NEXUS CADASTRAR MAE 55DDDNUMERO`
- `NEXUS CADASTRAR IRMA 55DDDNUMERO`
- `NEXUS CADASTRAR MEDICO 55DDDNUMERO`

**Consentimento e simulação**

- Cada voluntário cadastrado envia `ACEITO` a partir do próprio telefone, ou `PARAR` caso não queira participar. As respostas automáticas continuam tecnicamente restritas ao papel `PAI`; nos demais papéis, não prometer retorno automático.
- Depois de obter concordância explícita e escolher a hora do teste, o operador pode usar `NEXUS ABRIR AAAA-MM-DD HH:MM` (fuso America/Sao_Paulo). O código aceita somente início futuro em até 30 dias e não cria uma segunda janela automaticamente. **Não enviar esse comando sem acertar a hora com todos os participantes.**
- Durante os cinco minutos de simulação, o voluntário pode enviar `NEXUS PILOTO` e responder às três perguntas: motivo fictício, primeira consulta ou retorno, e apresentação/tipo de exames. Depois escolhe um horário fictício e envia `CONFIRMAR`. Nenhum dado pessoal ou clínico real deve ser enviado.
- O médico cadastrado pode solicitar `AGENDA` ou `RESUMO`; a leitura existe no código, mas o envio dessa resposta **não** está aprovado no gateway publicado.
- O operador pode usar `NEXUS RELATORIO` para gerar relatório técnico, que precisa ser conferido nos logs; não assumir resposta do WhatsApp.

## Critérios de aceite e evidências

- Mensagem de entrada autenticada aparece no Render como `NEXUS_FAMILY_PILOT result=accepted` (verificar `new=true` para evento novo).
- Para o papel `PAI`, envio autorizado aparece como `NEXUS_FAMILY_SEND result=accepted_by_meta`. Isso significa aceite pela Meta, não entrega no aparelho.
- Confirmar a entrega no celular e, quando houver, status `sent`/`delivered` assinado e registrado no banco.
- Provar que `PARAR`, repetição de mensagem, ausência de consentimento e fim dos cinco minutos bloqueiam o caminho de envio/reserva.
- Confirmar que o médico vê apenas a agenda fictícia e o briefing de três campos.
- Registrar no relatório final o que foi comprovado em ambiente real e o que foi apenas simulado, sem métricas inventadas.

## Pendências externas e de produção

- Número definitivo dedicado ao NEXUS ainda **não adquirido/verificado**. A integração atual usa número de teste da Meta; ativar número definitivo requer controle do número e verificação legítima. Não contratar serviço sem autorização do titular.
- Integração real do Google Calendar, autorização comercial da Meta, modelos de mensagens, guarda LGPD, contratos e migração do PostgreSQL gratuito são trabalhos separados.
- Não ampliar os destinatários liberados para envio nem transformar este piloto familiar em atendimento clínico real sem uma etapa adicional de autorização e validação.
