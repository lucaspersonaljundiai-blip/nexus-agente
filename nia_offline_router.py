"""Transport-free NIA suggestion router. Never invokes booking or WhatsApp."""
from dataclasses import dataclass
import re
import unicodedata

_ACTION = re.compile(r"\b(agend\w*|marc\w*|remarc\w*|reagend\w*|cancel\w*|desmarc\w*|confirm\w*|consult\w*|horari\w*|vag\w*|disponib\w*)\b", re.I)
_SENSITIVE = re.compile(r"\b(?:[0-9]{3}[-. ]?[0-9]{3}[-. ]?[0-9]{3}[-. ]?[0-9]{2}|[0-9]{2}\s?9?[0-9]{4}[- ]?[0-9]{4}|exame\w*|diagnostic\w*|sintoma\w*|medicamento\w*)\b", re.I)

def _normalize(text):
    return "".join(ch for ch in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(ch))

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
    normalized = _normalize(message)
    if _ACTION.search(normalized):
        return NIAResult("authorized_workflow_required",
                         "Vou encaminhar sua solicitação de agenda para o atendimento autorizado.",
                         True)
    if _SENSITIVE.search(normalized) or not synthetic_only or consent is not True or adapter is None:
        return NIAResult("human_required", "Vou encaminhar você para a recepção.")
    try:
        answer = adapter.reply(message)
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("Empty suggestion")
    except Exception:
        return NIAResult("human_required", "Vou encaminhar você para a recepção.")
    # A model may contradict its instructions. Never surface booking claims as a draft.
    normalized_answer = _normalize(answer)
    if re.search(r"\\b(agendad\\w*|marcad\\w*|remarcad\\w*|cancelad\\w*|confirmad\\w*|reservad\\w*)\\b", normalized_answer):
        return NIAResult("human_required", "Vou encaminhar você para a recepção.")
    # This output is an untrusted draft, never an outbound message.
    return NIAResult("draft_only", answer)
