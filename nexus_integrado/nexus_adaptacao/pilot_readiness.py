"""Fail-closed production readiness evaluator, independent of credentials.

Evidence must be collected by an operator; this is not an external verification.
Never put OAuth tokens, passwords, phone numbers or patient details in evidence.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

GATES = {
    'meta_whatsapp': 'Meta oficial, token seguro, webhook autenticado e fluxo inbound/outbound',
    'google_oauth': 'OAuth próprio por clínica, escopos mínimos e teste de revogação',
    'calendar_mutations': 'Escrita autorizada com revalidação, deduplicação e reconciliação',
    'tenant_isolation': 'Autorização e isolamento entre clínicas auditados',
    'production_database': 'Persistência transacional confiável, migração e acesso restrito',
    'backup_restore': 'Restauração de backup demonstrada e RPO/RTO definidos',
    'privacy_lgpd': 'Base legal, termos, retenção, consentimentos e resposta a titulares',
    'monitoring_incidents': 'Alertas, revisão humana, plano de incidentes e kill switch',
    'end_to_end_pilot': 'Piloto fictício completo, testes de falhas, revisão e aprovação formal',
}

@dataclass(frozen=True)
class Evidence:
    ok: bool
    reference: str
    verified_at: datetime
    environment: str


def assess_production_readiness(evidence: dict[str, Evidence], *, now: datetime,
                                max_evidence_age_days: int = 30) -> dict:
    if not isinstance(evidence, dict) or not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('Argumentos ou relógio inválidos')
    if type(max_evidence_age_days) is not int or max_evidence_age_days < 1 or max_evidence_age_days > 365:
        raise ValueError('Validade inválida')
    if unknown := set(evidence) - set(GATES):
        raise ValueError('Controles desconhecidos: ' + ','.join(sorted(unknown)))
    missing = []
    approved = []
    threshold = now.astimezone(timezone.utc) - timedelta(days=max_evidence_age_days)
    for gate in GATES:
        item = evidence.get(gate)
        valid = (isinstance(item, Evidence) and item.ok is True and
                 item.environment == 'production' and isinstance(item.reference, str) and
                 len(item.reference.strip()) >= 6 and len(item.reference) <= 200 and
                 isinstance(item.verified_at, datetime) and item.verified_at.tzinfo is not None and
                 item.verified_at.utcoffset() is not None and
                 threshold <= item.verified_at.astimezone(timezone.utc) <= now.astimezone(timezone.utc))
        (approved if valid else missing).append(gate)
    return {
        'production_authorized': False,  # human, provider and clinical approvals are *always* separate
        'technical_gates_satisfied': len(missing) == 0,
        'passed': approved,
        'blocked': missing,
        'passed_count': len(approved),
        'total': len(GATES),
        'requires_explicit_human_approval': True,
        'evaluation_only': True,
    }
