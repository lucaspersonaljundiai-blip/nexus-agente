# Contrato operacional: Meta WhatsApp Cloud API + Google Calendar

**Não implementado nesta entrega** — especificação testável para integração por credenciais autorizadas, sem acesso a pacientes reais.

## Ciclo de mensagem

1. Receber POST autenticado por assinatura Meta baseada nos bytes originais da requisição; negar assinatura ausente, timestamp incompatível quando disponível, tenant desconhecido ou `phone_number_id` não autorizado. Responder ACK rápido e colocar evento na fila transacional.
2. Verificar opt-in de serviço por paciente/clínica e janela/regra de categoria de mensagem conforme políticas vigentes da Meta. Persistir identificador de evento sem dados sensíveis e deduplicar por `(clinic_id, provider_message_id, event_type)`.
3. Conteúdo de botões precisa de vínculo autenticado com `(clinic_id, sender_id, offer_id, option_id, expiry)`; token expirado, de outra clínica, ou replay invalidado não pode agendar.
4. Quando o paciente informa preferência, ler disponibilidade permitida de todos os recursos/calendários do serviço antes de montar enquete. Não oferecer horário já ocupado; se houver conflito posterior, recusar com proposta alternativa.
5. Primeiro clique seleciona; segundo clique separado **confirma**. Revalidar disponibilidade no segundo clique e bloquear reserva concorrentemente.
6. Escrita Google somente quando a clínica autorizou escopo apropriado e configuração de integração está ativa; observar `calendar_id`/profissional/recurso e idempotência, armazenar relação local/external event/version.
7. Se a gravação externa for incerta, deixar reserva em estado pendente e reconciliar por leitura antes de enviar confirmação ao paciente. Não duplicar consulta. Auditoria técnica sem texto de atendimento ou conteúdo de exames.
8. Retorno de status Meta (`sent`, `delivered`, `read`, `failed`) é evento distinto de mensagem recebida. Só entrega autenticada vinculada a resposta de serviço pode alimentar faturamento mensal.

## Segurança e operações

- O conector Google Calendar do ChatGPT **não** é o token OAuth do NEXUS. Credenciais por clínica em cofre de segredos, criptografia, escopos mínimos, revogação e isolamento.
- Nunca usar a agenda particular do usuário ou calendário de produção para testes. Agendas de teste devem conter só registros fictícios e ser autorizadas para cada operação.
- Webhooks retornam respostas rapidamente. Redrive apenas de eventos classificados inequivocamente como não enviados; entrega ambígua entra em revisão operacional.
- Limites de taxa por clínica, auditoria de falhas, métricas de latência e alertas. Evitar saliência de dados sensíveis em erros HTTP/logs.
- Não supor que a transação local possa abranger Meta/Google; usar saga, estado de compensação e reconciliação segura.

## Mapa de testes indispensáveis

- Dois cliques em ordem, duplicados, trocados, fora do prazo, de outra clínica, de outro remetente.
- Queda antes e depois de criar evento Google; reconciliação com evento existente, sem duplicidade.
- Token OAuth revogado, 401/403/429, quota, fuso, horário de verão e leitura parcial de múltiplos recursos.
- Meta entrega status reordenado, duplicado ou falho; assinatura inválida nunca movimenta receita.
- Cancelamento, antecipações em cadeia e bloqueio de oferta velha após mudança externa.
- Operador pausa atendimento enquanto um worker processa evento; nenhuma retomada automática de entrega incerta.

## Critério de conclusão

A integração estará completa apenas após teste end-to-end com sandbox oficial autorizado, evidência de escrita em agenda **fictícia** por autorização específica, auditoria de isolamento de clínicas e aprovação humana. Este documento não atesta que isso ocorreu.
