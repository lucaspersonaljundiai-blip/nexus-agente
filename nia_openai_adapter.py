"""Optional NIA text suggestion adapter; never grants booking authority."""
import json
import os
from urllib.request import Request, urlopen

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
        self.model = model

    def reply(self, message, *, system_instruction=DEFAULT_INSTRUCTIONS, synthetic=False):
        if not self.enabled:
            raise RuntimeError("NIA OpenAI disabled")
        if not isinstance(message, str) or not message.strip() or len(message) > 4000:
            raise ValueError("Invalid message")
        if not isinstance(system_instruction, str) or not system_instruction.strip():
            raise ValueError("Invalid instructions")
        payload = {"model": self.model, "instructions": system_instruction,
                   "input": message, "store": False, "max_output_tokens": 250}
        if self.transport is not None:
            response = self.transport(payload)
        else:
            if synthetic is not True:
                raise RuntimeError("Explicit synthetic input attestation required")
            if not self.allow_network:
                raise RuntimeError("Network disabled: explicit allow_network required")
            key = os.environ.get("OPENAI_API_KEY")
            if not key:
                raise RuntimeError("Missing OPENAI_API_KEY")
            request = Request("https://api.openai.com/v1/responses",
                              data=json.dumps(payload).encode("utf-8"),
                              headers={"Authorization": "Bearer " + key,
                                       "Content-Type": "application/json"}, method="POST")
            with urlopen(request, timeout=15) as stream:
                response = json.load(stream)
        if not isinstance(response, dict):
            raise RuntimeError("Invalid model response")
        if response.get("status") not in (None, "completed"):
            raise RuntimeError("Incomplete model response")
        output = response.get("output", [])
        if not isinstance(output, list):
            raise RuntimeError("Invalid output")
        texts = [part.get("text", "") for item in output if isinstance(item, dict)
                 and item.get("type") == "message"
                 for part in item.get("content", []) if isinstance(part, dict)
                 and part.get("type") == "output_text" and isinstance(part.get("text"), str)]
        result = "".join(texts).strip()
        if not result:
            raise RuntimeError("No model text returned")
        return result
