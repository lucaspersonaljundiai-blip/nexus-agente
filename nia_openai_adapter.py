"""Optional NIA text suggestion adapter; never grants booking authority."""
import json

ALLOWED_MODELS = frozenset({"gpt-4.1-mini"})

DEFAULT_INSTRUCTIONS = (
    "Você é a NIA, assistente de atendimento. Responda dúvidas gerais de forma breve. "
    "Nunca afirme que uma consulta foi marcada, remarcada ou cancelada. "
    "Não invente horários, disponibilidade ou dados de pacientes. "
    "Encaminhe solicitações de agenda ao fluxo transacional autorizado."
)

class NIAOpenAI:
    def __init__(self, *, enabled=False, transport=None, model="gpt-4.1-mini", allow_network=False, synthetic_only=True):
        if type(enabled) is not bool:
            raise ValueError("enabled must be boolean")
        if type(allow_network) is not bool:
            raise ValueError("allow_network must be boolean")
        if synthetic_only is not True:
            raise ValueError("Real patient data is not supported")
        self.synthetic_only = True
        self.allow_network = allow_network
        self.enabled = enabled
        self.transport = transport
        if model not in ALLOWED_MODELS:
            raise ValueError("Model not approved for pilot")
        self.model = model

    def reply(self, message, *, system_instruction=DEFAULT_INSTRUCTIONS, synthetic=False):
        if not self.enabled:
            raise RuntimeError("NIA OpenAI disabled")
        if synthetic is not True:
            raise ValueError("Synthetic requests only")
        if not isinstance(message, str) or not message.strip() or len(message) > 4000:
            raise ValueError("Invalid message")
        if not isinstance(system_instruction, str) or not system_instruction.strip() or len(system_instruction) > 4000:
            raise ValueError("Invalid instructions")
        payload = {"model": self.model, "instructions": system_instruction,
                   "input": message, "store": False, "max_output_tokens": 250}
        if self.transport is not None:
            if self.allow_network:
                raise RuntimeError("Network transport blocked pending independent security review")
            response = self.transport(payload)
        else:
            # No paid calls until an atomic, persistent budget ledger is validated.
            raise RuntimeError("Paid transport blocked pending durable budget gate")
        if not isinstance(response, dict):
            raise RuntimeError("Invalid model response")
        if response.get("status") != "completed":
            raise RuntimeError("Incomplete model response")
        output = response.get("output", [])
        if not isinstance(output, list):
            raise RuntimeError("Invalid output")
        texts = []
        for item in output:
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            if item.get("status") not in (None, "completed"):
                raise RuntimeError("Incomplete message")
            parts = item.get("content")
            if not isinstance(parts, list):
                raise RuntimeError("Invalid message content")
            for part in parts:
                if not isinstance(part, dict):
                    raise RuntimeError("Invalid output part")
                if part.get("type") == "output_text":
                    value = part.get("text")
                    if not isinstance(value, str):
                        raise RuntimeError("Invalid output text")
                    texts.append(value)
        result = "".join(texts).strip()
        if not result:
            raise RuntimeError("No model text returned")
        if len(result) > 2000:
            raise RuntimeError("Model text exceeds draft limit")
        return result
