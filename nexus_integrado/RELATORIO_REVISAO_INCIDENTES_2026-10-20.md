# NEXUS — Fila de revisão supervisionada (20/10/2026)

## Resultado verificado

- **1.147 testes aprovados**: 231 históricos + 916 atuais. A versão anterior tinha 1.125, portanto 22 testes de incidente são novos.
- **22 testes específicos** cobrem criticidade, reconhecimento, permissões, migração de bancos pausados anteriores, persistência, concorrência, isolamento por clínica, falhas de transação e rotas HTTP locais.
- Execução demonstrativa com dados fictícios: alerta local de prioridade alta, reconhecimento sem reativação, retomada aprovada, novo incidente crítico detectado automaticamente, operação bloqueada; sem envios externos.
- Código original preservado: novas funcionalidades isoladas em `incident_review.py`, integradas a `operational_safety.py`, `scheduling_service.py` e `scheduling_server.py`.

## Comportamento implementado

1. **Abertura atômica:** cada transição de `running` para `paused` abre um único ticket vinculado à transição e salvo na mesma transação SQLite. Repetidas falhas durante a pausa não disparam tickets adicionais.
2. **Fila por clínica:** a API retorna prioridades e ações padronizadas, sem dados de pacientes. Incidentes críticos/altos não reconhecidos aparecem no contador de atenção administrativa.
3. **Reconhecimento:** somente administrador; comando idempotente, registrando no máximo uma mudança e sem liberar o atendimento. Operadores podem consultar, não reconhecer.
4. **Fechamento:** liberação administrativa já existente conclui o incidente na mesma transação, somente se a integridade local permitir. Uma liberação abortada preserva o bloqueio e ticket.
5. **Auditoria:** eventos de abertura, reconhecimento e fechamento por episódio; consultas locais autenticadas. Recupera estado anterior pausado, incluindo bancos criados pela versão 1.125, sem duplicidade.
6. **Filosofia:** nenhum alerta automático para o médico, nenhum WhatsApp e nenhum envio de dados.

## Qualidade, segurança e limites

- Os testes são **simulações locais**. Não verificam integração em produção com Google Agenda ou WhatsApp.
- Ainda falta exigir comprovante de leitura fresca do Google antes de `safety_resume` após falha externa; a liberação atual valida apenas a integridade local.
- SQLite é transacional localmente, mas os trabalhadores externos exigem fencing e reconciliadores próprios.
- Auditoria não é inviolável contra acesso privilegiado ao arquivo. Falta segurança de produção (LGPD, autenticação de produção, logs externos, backups, monitoramento e hospedagem).
- Avisos de conexões SQLite não fechadas persistem em testes históricos; não são falhas dos testes, mas são uma pendência.
- Projeto NÁUTILOS permanece independente.

## Arquivos principais

- `nexus_adaptacao/incident_review.py`
- `tests/test_incident_review.py`
- `demo_incident_review.py`
- `README_INCIDENT_REVIEW.md`
- `nexus_adaptacao/operational_safety.py`, `scheduling_service.py`, `scheduling_server.py` (integrações)

## Reprodução

```bash
python -m unittest discover -s . -p 'teste*.py' -q
python -m unittest discover -s tests -p 'test*.py' -q
python demo_incident_review.py
```
