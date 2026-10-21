# Assistente NEXUS — Fila de revisão de incidentes (versão local)

**Objetivo:** manter o médico em paz, preservando a segurança operacional. Eventos de erro geram **um ticket por episódio de pausa por clínica**, sem notificação automática a profissional ou paciente. O administrador pode visualizar, reconhecer e acompanhar a revisão com API autenticada apenas no loopback local.

## Componentes novos

- `nexus_adaptacao/incident_review.py`: tabela SQLite `incident_reviews` (estado `open`, `acknowledged`, `resolved`) e log `incident_review_events`; todos por clínica e sequência de pausa. Dados permitidos: motivo **enumerado**, prioridade, ação recomendada enumerada e timestamps. **Sem nomes, CPF, contato, dados clínicos ou texto livre.**
- `operational_safety.py`: criação do ticket na **mesma transação** que suspende novas ações. Repetir a mesma pausa não gera novos tickets. Reativar a clínica encerra o ticket na mesma transação; se integridade estiver ruim, ambos permanecem bloqueados. Registros de pausas anteriores podem ser retomados automaticamente quando a versão atual acessar o estado pausado.
- `scheduling_service.py`: os comandos `incident_queue`, `incident_audit` (operador/admin) e `incident_ack` (**somente admin**) funcionam também com clínica pausada.
- `scheduling_server.py`: três novas rotas POST `/api/incident_queue`, `/api/incident_audit` e `/api/incident_ack`, **apenas localhost e usando as credenciais locais de demonstração**. Não são APIs de produção.

## Uso do serviço Python

```python
service.execute(admin, 'safety_pause', {'reason':'calendar_unavailable'}, now=agora)
service.execute(operator, 'incident_queue', {}, now=agora)
service.execute(admin, 'incident_ack', {'pause_sequence':1, 'review_acknowledged':True}, now=agora)
service.execute(admin, 'incident_audit', {'pause_sequence':1}, now=agora)
# Reconhecer != reativar. Exige revisão e integridade local.
service.execute(admin, 'safety_resume', {'review_acknowledged':True}, now=agora)
```

## Prioridades e ações

| Motivo | Prioridade | Ação sugerida |
|---|---|---|
| `integrity_issue` | crítica | inspecionar consistência local |
| `provider_conflict` | crítica | reconciliar eventos externos |
| `calendar_unavailable` | alta | comprovar atualização completa da agenda |
| `operator_review` | normal | revisar solicitação do operador |
| `manual_pause` | baixa | revisar suspensão voluntária |

O painel de revisão **não envia alertas**. O sinal `admin_attention_required` refere-se apenas a um ticket crítico/alto ainda não reconhecido. O campo `doctor_notification_scheduled=false` protege a filosofia de não interromper o profissional indevidamente. O transporte real precisará de política explícita de aviso por clínica, permissões e deduplicação de notificações **antes** de ativação.

## Testes e demonstração

```bash
python -m unittest discover -s . -p 'teste*.py' -q
python -m unittest discover -s tests -p 'test*.py' -q
python demo_incident_review.py
```

## Limitações antes do piloto real

1. Uma liberação administrativa de clínica registrada com a integração Google tipada agora exige nova validação integral das agendas e integridade local; nos pilotos sem esse vínculo permanece apenas a integridade local. **Não comprova conexão a Google real** sem OAuth e leitor configurados nem a reconciliação de trabalhadores externos.
2. A transação SQLite garante atomicidade **dentro do arquivo local**, não garante atomicidade entre banco, Google e WhatsApp. Workers externos não são controlados por este módulo.
3. O log local de auditoria **não é imutável contra administrador do banco**. Para produção, exigir auditoria fora do mesmo banco, logs seguros, backup testado, gestão de segredos e LGPD.
4. Não existe alerta automático, integração com WhatsApp, nem webhook real. O fluxo seguro está **desligado** para produção.
5. Existem avisos históricos de recursos SQLite abertos em alguns testes legados, que precisam limpeza antes de implantar.

**NÁUTILOS permanece independente.**
