# Segurança, multi-clínica, escala e decisão de implantação

## Requisitos mínimos

- Isolamento forte por `clinic_id` **em cada consulta e comando**, inclusive worker, logs, cache, arquivos, tokens, calendar_id e filas. Nunca confiar somente no valor de clínica vindo do cliente HTTP.
- Autenticação/admin com menor privilégio, MFA administrativo, revogação e trilha de mudanças. Pacientes não recebem acesso ao painel clínico por simples click de agenda.
- Criptografia em trânsito e repouso; segredos no gerenciador dedicado; não registrar mensagens de paciente, laudos, exames, tokens, senhas em logs, faturamento ou indicadores.
- LGPD: inventário e classificação de dados, bases legais, papéis de controlador/operador, resposta a titulares, prazo de retenção, exclusão, contratos com operadores/suboperadores e avaliação de segurança específica para saúde.
- Backups testados por restauração, RPO/RTO aceitos e versionamento de migrações; não migrar banco de produção em uma só etapa sem rollback.
- SQLite serve ao protótipo. Para centenas de clínicas, avaliar PostgreSQL gerenciado com índices por tenant, segregação, transações, migrações idempotentes e filas duráveis. A escolha final depende de testes de carga.
- Estados de envio incerto não podem disparar retry cego. Verificar provedor e tomar decisão administrativa antes de reenviar.
- Observabilidade: atraso de fila, erros de OAuth, webhook negado, duplicações, disponibilidade desatualizada, idempotência e segurança, com alarmes e runbook.

## Gates de produção — 9

`pilot_readiness.py` só reconhece evidência recente, vinculada a `production`, para cada gate: Meta, OAuth Google, gravação/reconciliação de calendário, isolamento multi-clínica, banco transacional, backup/restauração, LGPD, monitoramento/incidentes e piloto ponta a ponta. **Mesmo nove gates presentes não autorizam operação**: sempre exigir aprovação humana separada. Nada neste documento confirma qualquer gate.

## Testes de escala essenciais

- 100 clínicas fictícias em paralelo com políticas distintas e nenhuma leitura cruzada.
- Simulação de 10× pico de webhook; filas saturadas não podem causar perda irreconciliável.
- Cancelamento/antecipação simultânea com Google 429/timeout; nunca manter vaga prometida indevidamente.
- Restauração a partir de backup e comparação de operações externas ainda pendentes.
- Auditoria de logs com dados sintéticos, secrets scanning e verificação de privilégios.
