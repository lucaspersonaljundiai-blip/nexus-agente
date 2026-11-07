"""Transport-free NIA suggestion router. Never invokes booking or WhatsApp."""
from dataclasses import dataclass
import re

_ACTION = re.compile(r"\b(agendar|marcar|remarcar|reagendar|cancelar|desmarcar|confirmar|consulta|hor[aá]rio|vaga)\b", re.I)

@dataclass(frozen=True)
class NIAResult:
    status: str
    text: str
    requires_authorized_workflow: bool = False
    sent: bool = False
    booking_performed: bool = False

def route_text(message, *, adapter=None, consent=False, synthetic_only=True):
    """Only synthetic non-scheduling requests may reach a model in this pilot."""
    if not isinstance(message, str) or not message.strip() or len(message) > 2000:
        raise ValueError("Invalid message")
    if _ACTION.search(message):
        return NIAResult("authorized_workflow_required",
                         "Vou encaminhar sua solicitação de agenda para o atendimento autorizado.",
                         True)
    if not synthetic_only or consent is not True or adapter is None:
        return NIAResult("human_required", "Vou encaminhar você para a recepção.")
    try:
        answer = adapter.reply(message)
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("Empty suggestion")
    except Exception:
        return NIAResult("human_required", "Vou encaminhar você para a recepção.")
    # This output is an untrusted draft, never an outbound message.
    return NIAResult("draft_only", answer)
