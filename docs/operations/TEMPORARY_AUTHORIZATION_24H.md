# Autorizações temporárias e janelas do NEXUS: padrão de 24 horas

Diretriz expressa do responsável em 14/11/2026 (America/Sao_Paulo): todas as novas janelas operacionais de teste e autorizações temporárias de trabalho do NEXUS devem ter duração padrão de 24 horas, contadas da ativação. A autorização pode ser revogada antes disso. Não criar novos testes completos com janela de cinco minutos por padrão.

Esta diretriz altera a duração do trabalho autorizado; não amplia destinatários, dados, ambientes, custos ou privilégios. O piloto atual continua somente TESTE, no número do próprio responsável já consentido, sem produção ou contratação de recursos pagos.

## Aplicação

- Registrar ativação e vencimento, com horário de Brasília na comunicação e instantes UTC no armazenamento.
- Durante as 24 horas, continuar as ações já autorizadas sem solicitar novamente a mesma permissão por rotina interna.
- Preservar integralmente aprovações consumidas, operações e históricos anteriores. Não estender nem reabrir os registros das janelas encerradas.
- Tokens de acesso de Google/Meta e demais provedores conservam a validade real definida pelo emissor. Renovar pelo mecanismo normal autorizado quando suportado; jamais falsificar vencimentos ou contornar revogação.
- CSRF, nonce OAuth, códigos de login, URLs assinadas, locks e heartbeats são mecanismos de protocolo/segurança, não a duração da autorização de trabalho. Seus prazos técnicos continuam adequados à função; a aplicação deve administrá-los dentro do período de trabalho autorizado sem pedir nova permissão genérica.
- Não considerar timeout de processo, expiração de token ou sinal de vida como encerramento normal de um teste incompleto: manter custódia e renovação válidas, ou registrar o bloqueio real e interromper efeitos de forma segura.

## Estado de implementação em 15/11/2026 UTC

A sessão de operador de 24 horas já existe. A janela operacional anterior de cinco minutos encerrou e permanece no histórico. O runtime da janela e as restrições PostgreSQL ainda aceitam somente cinco minutos/duas horas; a custódia atual executada durante build tem limite de 16 minutos e exige cobertura integral dos tokens sem renovar durante o teste. Portanto, a autorização operacional contínua de 24 horas AINDA NÃO ESTÁ ATIVA.

Antes do próximo teste completo, implementar e verificar: perfil operacional 86400 segundos; migração das restrições de duração sem modificar registros anteriores; alinhamento dos vencimentos de sessão/política/escopo à ativação; custódia contínua fora de um build temporário; renovação durável de READ/WRITE sob exclusão e conciliação em caso de incerteza; encerramento/revogação em todas as etapas. Não confundir a existência da sessão de 24 horas com a comprovação de operação contínua por 24 horas.
