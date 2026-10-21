# NEXUS — Recuperação conservadora de resultado incerto de mensagens

**Protótipo local, 20/10/2026. Não conecta WhatsApp, pacientes ou agenda real.**

## Problema e solução

Uma mensagem pode ter sido aceita por um provedor antes de uma queda de processo, sem que o NEXUS receba a confirmação. Tratar automaticamente o fim do *lease* como falha comprovada poderia reenviar a mesma oferta. Adicionou-se uma política por clínica que põe os *handoffs* incertos em revisão sem novo envio:

- `hold_uncertain_delivery=True` na criação de `CascadeEngine` ou `SchedulingService` ativa um registro persistente em `cascade_delivery_policy` para **a clínica**.
- Uma vez ativada, a política continua em vigor em instâncias reiniciadas, mesmo que não passem a opção (migração aditiva; não permite reduzir proteção por omissão de flag).
- Um `leased` expirado vai a `review_required`; se uma proposta arrendada fica inválida (consentimento, expiração, oferta alterada), vai a revisão, em vez de `obsolete` silencioso.
- Em modo conservador, `outbox_release` **também** vai a `review_required`, porque o protótipo não tem prova verificável de que nada foi transmitido externamente.
- `cascade_delivery_uncertainties` salva, sem nomes ou telefone, o código da causa (`lease_expired`, `offer_changed`, `ambiguous_release`) uma vez por oferta.
- `safety_status` devolve `held_handoff_count` e `admin_attention_required`. Em `safety_held_handoffs` o administrador vê apenas IDs internos e datas; em `safety_discard_handoff` registra a revisão e descarta a tentativa local. **Isso não prova entrega nem não entrega**.
- Uma proposta **ainda não arrendada** permanece compatível com o fluxo normal (e pode ficar `obsolete` sem revisão ao se tornar inválida).
- Mesmo após um administrador descartar o envio incerto, o NEXUS não reinicia o contato automaticamente.

## Habilitação

```python
from nexus_adaptacao.scheduling_service import SchedulingService
service = SchedulingService(db_path, refresh, hold_uncertain_delivery=True)
```

ou

```python
from nexus_adaptacao.cascade import CascadeEngine
engine = CascadeEngine(agenda, refresh=refresh, hold_uncertain_delivery=True)
```

**Obrigatório habilitar antes de experimentar qualquer worker de transporte externo.** O modo antigo, que pode recuperar leases expirados por retry, continua apenas para testes de compatibilidade, por isso o novo parâmetro é explicitamente opt-in. A política fica salva para cada clínica até uma migração administrativa futura; não há interface para desabilitá-la.

## Validação

```bash
PYTHONPATH=.:tests python -m unittest -q test_uncertain_delivery_recovery
PYTHONPATH=.:tests python demo_uncertain_delivery.py
python run_tests_partitioned.py
```

- 18 testes específicos novos (expiração, resultado ambíguo, persistência, consentimento, isolamento, concorrência, rollback, dados mínimos e alerta administrativo).
- 231 testes históricos + 979 atuais = **1.210 testes aprovados**, executados por grupos. Os testes são locais e determinísticos.

## Limitações incontornáveis nesta etapa

Não há garantia de exatamente um envio, não há idempotência de provedor, reconciliação de recibos de entrega, OAuth do Google em produção, WhatsApp API, operação distribuída nem conformidade LGPD demonstrada. Uma chamada de rede pode completar após um pré-check; o NEXUS ainda não possui fencing externo. O status `handed_off` não significa mensagem entregue ao paciente. Um serviço de mensagens real exige credenciais segregadas, endpoints autenticados, idempotência acordada com o provedor, verificação de consentimento, observabilidade e testes de rede.

O projeto NÁUTILOS não foi alterado.
