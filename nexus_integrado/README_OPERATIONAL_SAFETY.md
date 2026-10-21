# NEXUS — Pausa de segurança por clínica (protótipo local)

**Escopo:** defesa adicional local em SQLite para interromper novas ações de agendamento de uma clínica após erro de calendário, detecção de inconsistência ou ordem administrativa. Não é uma ferramenta de monitoramento contínuo e **não controla processos externos fora deste código**. Somente pacientes fictícios, sem envio ou alteração no Google.

## O que está implementado

- Registro único de estado **running / paused** por clínica, mantido em SQLite após reinicializações.
- Registro imutável de transições com sequência monotônica por clínica e códigos predefinidos. Sem nomes, telefones, diagnósticos ou textos livres que possam vazar informações clínicas.
- Detecção de inconsistências via `inspect_agenda` antes de ações novas da API; problema detectado **pausa** a clínica e bloqueia operações seguintes até revisão.
- Se uma operação da API local apresentar `CalendarReadOnlyError`, suspende as seguintes ações. A operação que falhou continua com erro apropriado.
- Controle manual **safety_pause**, consulta **safety_status**, histórico **safety_history** e liberação **safety_resume**. Pausa e liberação somente para papel `clinic_admin`; diagnóstico para `operator` e `clinic_admin`.
- A liberação exige `review_acknowledged: true` e ausência de inconsistências locais. **Nas clínicas registradas com `make_scheduling_refresh`, também exige nova leitura completa e posterior à pausa de todos os calendários configurados.** Clínicas puramente offline conservam somente a checagem local; nada comprova conexão Google real.
- Verificação de estado no serviço de agendamento e no início das transações operacionais de cascata, reserva, antecipação e cancelamento. Essas últimas funcionam somente com o simulador do calendário.
- API HTTP **apenas loopback** com autenticação local: rotas POST `/api/safety_status`, `/api/safety_history`, `/api/safety_pause`, `/api/safety_resume`. Os limites dessa autenticação de testes permanecem.
- A pausa não apaga ofertas, reservas pendentes, solicitações de recuperação nem histórico. Consultas de status e integridade continuam acessíveis para revisão.

## Exemplo usando a interface de serviço

```python
service.execute(admin, 'safety_pause', {'reason': 'manual_pause'}, now=agora)
service.execute(operator, 'safety_status', {}, now=agora)
service.execute(admin, 'safety_resume', {'review_acknowledged': True}, now=agora)
```

Motivos possíveis: `manual_pause`, `calendar_unavailable`, `integrity_issue`, `provider_conflict` e `operator_review`. Não passe textos médicos ou identificadores nos motivos. A justificativa textual, quando indispensável, deve ficar em um sistema de auditoria de acesso restrito separado.

## Demonstração e testes

```bash
python demo_operational_safety.py
python run_tests.py
```

## Limites importantes antes de qualquer uso real

1. A verificação local ocorre antes das chamadas: isto **não equivale a um bloqueio distribuído atômico** contra outros processos que gravem diretamente no Google/WhatsApp. Operações externas já em execução podem terminar depois da pausa. Cada worker real precisará de controle de estado com fencing/revisão e reconciliação posterior.
2. Nas clínicas com integração tipada Google, a retomada exige uma **nova validação completa e com carimbo posterior à pausa**; isso foi implementado no motor local com leitor injetado. A comprovação de leitura ao Google real ainda exige credenciais e ambiente de integração autorizados.
3. Necessários hospedagem segura, autenticação real, trilha de auditoria assinada/imutável fora do SQLite, políticas de LGPD, bloqueio de tráfego durante incidentes, monitoramento e estratégia de backup/restauração.
4. Permanecem avisos históricos de conexões SQLite não fechadas em algumas rotinas de teste. Revisar gestão de conexões antes do piloto.
5. Nenhuma rota de gravação de calendário real nem envio de mensagens foi ativada. O NÁUTILOS continua independente.
