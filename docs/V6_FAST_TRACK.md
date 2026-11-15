# V6 fast track — execução independente

Objetivo: primeiro agendamento de teste WhatsApp → PostgreSQL → Google Agenda → confirmação, sem produção e sem reusar identificadores de execuções anteriores.

## Trilhas em paralelo

1. **Banco**: adaptar a reserva transacional existente, com namespace de teste separado, chave idempotente por operação, exclusão mútua e recibos persistidos. Testar concorrência e rollback em PostgreSQL descartável.
2. **Agenda**: integrar a leitura de ocupação e CREATE com calendário de teste autorizado, readback por identificador de operação, sem repetir escrita em resultado UNKNOWN.
3. **WhatsApp**: conectar o webhook de teste à V6 e confirmar somente após recibo persistido do evento correto; verificar texto, áudio, imagem e fuso America/Sao_Paulo.
4. **Executor**: START apenas com gate transacional e consentimento válido, STOP/expiração impedindo novas escritas, reconciliação e watchdog sem fechamento fictício.

## Gates de liberação

- Testes unitários e integração com PostgreSQL descartável aprovados.
- Verificação de credenciais e escopo do calendário de teste, sem expor segredos.
- Prova de um CREATE e readback controlados; nenhuma duplicidade sob retry/timeout.
- Revisão independente antes de deploy.
- Implantar somente serviço de teste selecionado; registrar commit, logs sanitizados e rollback.
- Ensaio E2E com destinatários autorizados, sem mensagens fora do piloto.

Não executar START nem deploy com adaptadores incompletos. Sem criação de serviço pago.
