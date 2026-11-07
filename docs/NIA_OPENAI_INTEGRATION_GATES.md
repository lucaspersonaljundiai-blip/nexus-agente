# NIA/OpenAI — integração isolada (rascunho)

## Escopo
O adaptador é opcional e desligado por padrão. Nenhum webhook, banco, agenda ou envio de WhatsApp é conectado nesta PR. O modelo produz **sugestões de texto**, não decisões de agendamento.

## Barreiras antes de ativar
- Confirmar interface com o fluxo existente, sem permitir que texto do modelo confirme, remarque ou cancele consultas.
- Testar política de dados: não enviar nomes, telefones, motivos clínicos, exames ou outros dados pessoais ao modelo sem base legal e revisão de privacidade.
- Implementar limites por chamada, quota mensal e desligamento por orçamento. O teto de US$ 5 aprovado não é aplicado automaticamente pela API nem por este adaptador.
- Validar modelo disponível, cobrança, falhas 401/403/429/5xx, timeout e fallback humano.
- Guardar OPENAI_API_KEY exclusivamente em segredo de backend; nunca em GitHub, chat, frontend ou logs.
- Executar testes CI e revisão independente. Somente depois habilitar em ambiente descartável.
- Nenhum merge/deploy/uso real de pacientes autorizado por esta PR.

## Observações
O controle de agenda, autenticação e confirmação permanece com o runtime transacional do NEXUS. Mensagens geradas por IA são dados não confiáveis e não constituem autorização para alterar agenda.
