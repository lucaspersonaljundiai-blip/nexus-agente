"""NIA OpenAI Responses adapter. Disabled by default; no network calls on import."""
import json
import os
from urllib.request import Request, urlopen

class NIAOpenAI:
    def __init__(self, *, enabled=False, transport=None, model="gpt-4.1-mini"):
        self.enabled = enabled
        self.transport = transport
        self.model = model

    def reply(self, message, *, system_instruction="Você é a NIA, assistente de agendamento. Nunca confirme consultas sem confirmação transacional."):
        if not self.enabled:
            raise RuntimeError("NIA OpenAI disabled")
        if not isinstance(message, str) or not message.strip() or len(message) > 4000:
            raise ValueError("Invalid message")
        payload = {"model": self.model, "instructions": system_instruction,
                   "input": message, "store": False, "max_output_tokens": 250}
        if self.transport is not None:
            response = self.transport(payload)
        else:
            key = os.environ.get("OPENAI_API_KEY")
            if not key:
                raise RuntimeError("Missing OPENAI_API_KEY")
            request = Request("https://api.openai.com/v1/responses",
                              data=json.dumps(payload).encode("utf-8"),
                              headers={"Authorization": "Bearer " + key,
                                       "Content-Type": "application/json"}, method="POST")
            with urlopen(request, timeout=15) as stream:
                response = json.load(stream)
        texts = [part.get("text", "") for item in response.get("output", [])
                 if item.get("type") == "message" for part in item.get("content", [])
                 if part.get("type") == "output_text"]
        result = "".join(texts).strip()
        if not result:
            raise RuntimeError("No model text returned")
        return result
