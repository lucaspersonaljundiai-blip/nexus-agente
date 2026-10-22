"""NEXUS Admin: diagnóstico operacional e suporte, isolado do atendimento clínico.

Não é um agente autônomo em produção. O verificador consulta apenas o /healthz
público do webhook de laboratório. Chamados usam somente códigos não sensíveis.
Não recebe nem grava prontuários, contatos ou texto livre de reclamações.
Não envia WhatsApp, e-mail, não muda calendário ou banco e não usa IA paga.
Os conectores e permissões reais devem ser implementados separadamente.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.error import URLError, HTTPError
from urllib.request import Request, build_opener, HTTPRedirectHandler
from uuid import uuid4

HEALTH_URL = "https://nexus-whatsapp-webhook-probe.onrender.com/healthz"
# Nunca aceitar URLs arbitrárias de clientes para evitar SSRF.
CHECKS = (
    "whatsapp_receiver", "whatsapp_sender", "postgres",
    "google_calendar", "appointment_engine", "billing",
)
_RUNBOOK = {
    "whatsapp_no_receive": ("high", "Verificar webhook Meta, assinaturas, POST e fila de entrada.",
                            "whatsapp_receiver"),
    "whatsapp_no_reply": ("high", "Verificar credencial Meta e envios sem repetir chamadas incertas.",
                          "whatsapp_sender"),
    "calendar_not_updating": ("high", "Conferir autorização Google e sincronização; não confirmar vagas.",
                              "google_calendar"),
    "booking_mismatch": ("critical", "Suspender alterações da agenda envolvida e solicitar revisão humana.",
                         "appointment_engine"),
    "login_issue": ("normal", "Verificar autenticação e sessão; não solicitar senhas por mensagem.",
                    "authentication"),
    "app_slow": ("normal", "Verificar status do serviço, erros e latência no Render.",
                 "application"),
    "billing_question": ("normal", "Revisar contrato e lançamentos com operador autorizado.",
                         "billing"),
    "client_complaint": ("normal", "Registrar categoria e encaminhar à recepção responsável.",
                         "customer_service"),
    "privacy_concern": ("critical", "Interromper exposição, preservar evidências sem dados pessoais e escalar.",
                        "privacy"),
    "other": ("normal", "Obter somente passos de reprodução sem dados pessoais; análise manual.",
              "manual_review"),
}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class AdminTicket:
    ticket_id: str
    clinic_id: str
    issue_code: str
    source: str
    priority: str
    component: str
    next_action: str
    status: str = "awaiting_operator"
    customer_contact_approved: bool = False


def triage(*, clinic_id: str, issue_code: str, source: str = "operator") -> AdminTicket:
    """Proporciona um diagnóstico inicial sem usar relatos clínicos livres."""
    if (not isinstance(clinic_id, str) or not clinic_id or len(clinic_id) > 64
            or not all(c.isascii() and (c.isalnum() or c in "_-") for c in clinic_id)):
        raise ValueError("Identificador de clínica inválido")
    if issue_code not in _RUNBOOK:
        raise ValueError("Categoria desconhecida: encaminhar para revisão humana")
    if source not in ("operator", "customer", "monitor"):
        raise ValueError("Origem desconhecida")
    priority, action, component = _RUNBOOK[issue_code]
    return AdminTicket(uuid4().hex, clinic_id, issue_code, source,
                       priority, component, action)


def customer_reply_draft(ticket: AdminTicket) -> dict:
    """Sugere resposta sem envio, promessa de solução ou solicitação de dados pessoais."""
    if not isinstance(ticket, AdminTicket):
        raise TypeError("Chamado inválido")
    message = (
        "Olá! Recebemos seu relato sobre o funcionamento do NEXUS. "
        "Nossa equipe vai analisar e informar os próximos passos. "
        "Por segurança, não envie senhas, documentos ou dados de pacientes "
        "por esta conversa."
    )
    if ticket.issue_code in ("privacy_concern", "booking_mismatch"):
        message = (
            "Olá! Recebemos seu relato e encaminhamos o caso para análise "
            "da equipe responsável. Até a verificação, não faremos alterações "
            "na sua agenda por esta conversa. Não compartilhe dados "
            "sensíveis por mensagem."
        )
    return {
        "ticket_id": ticket.ticket_id,
        "text": message,
        "requires_operator_approval": True,
        "customer_contact_approved": False,
        "outbound_sent": False,
        "messages_sent": 0,
        "medical_guidance_included": False,
        "clinical_records_accessed": False,
    }


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def health_snapshot(*, request_timeout_seconds: float = 5) -> dict:
    """Consulta de LIVENESS, não prova de que cada função do NEXUS funciona."""
    if (isinstance(request_timeout_seconds, bool)
            or not isinstance(request_timeout_seconds, (float, int))
            or not 1 <= request_timeout_seconds <= 10):
        raise ValueError("Timeout inválido")
    request = Request(HEALTH_URL, method="GET",
                      headers={"Accept": "text/plain", "User-Agent": "NEXUS-Admin-Check/1"})
    state = "unavailable"
    # Rejeitar qualquer redirecionamento; não confiar em HTML ou status externos.
    try:
        opener = build_opener(_NoRedirect)
        with opener.open(request, timeout=request_timeout_seconds) as response:
            content = response.read(32)
            if response.status == 200 and content == b"alive":
                state = "responding"
            else:
                state = "unexpected_response"
    except (URLError, HTTPError, TimeoutError, OSError):
        state = "unavailable"
    # Componentes não verificados devem constar como DESCONHECIDOS, não 'OK'.
    return {
        "checked_at_utc": _stamp(),
        "service": "nexus-whatsapp-webhook-probe",
        "health_endpoint": "/healthz",
        "liveness": state,
        "overall_operational": "not_verified",
        "subsystems": {name: "not_checked" for name in CHECKS},
        "alerts": ([] if state == "responding"
                   else ["webhook_liveness_requires_operator_review"]),
        "patient_appointments_checked": False,
        "private_data_read": False,
        "messages_sent": 0,
        "automatic_fixes": 0,
        "ai_paid_requests": 0,
    }


def operator_report(ticket: AdminTicket | None = None) -> dict:
    """Visão segura de funções e próximos passos do agente administrativo."""
    return {
        "name": "NEXUS Administrativo",
        "role": "monitoramento_e_suporte_tecnico",
        "monitoring_requires_scheduler": True,
        "customer_whatsapp_auto_reply_enabled": False,
        "customer_messages_sent": 0,
        "paid_ai_usage_enabled": False,
        "status": "operational_module_only",
        "ticket": ({
            "ticket_id": ticket.ticket_id,
            "priority": ticket.priority,
            "component": ticket.component,
            "issue_code": ticket.issue_code,
            "next_action": ticket.next_action,
            "status": ticket.status,
        } if isinstance(ticket, AdminTicket) else None),
        "requires_real_connector_for": [
            "Render logs and alerts", "Google Calendar state",
            "customer support CRM", "approved WhatsApp delivery",
            "ticket persistence",
        ],
    }
