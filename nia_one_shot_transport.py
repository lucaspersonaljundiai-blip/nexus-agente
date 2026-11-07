"""One-shot OpenAI Responses HTTP transport, for independent review only.

Never invoked automatically. Caller must first obtain a committed PostgreSQL
budget reservation and durable dispatch claim, with an approved test environment.
No patient data. No automatic retry. No deployment in this change.
"""
import json
import os
from urllib.request import Request, HTTPRedirectHandler, build_opener
from nia_openai_adapter import DEFAULT_INSTRUCTIONS
from nia_fixed_pilot_fixture import require_fixed_pilot_input

ENDPOINT = "https://api.openai.com/v1/responses"

class NoRedirects(HTTPRedirectHandler):
    """Never create a second request, even to the same origin."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class OneShotResponsesTransport:
    def __init__(self, *, explicitly_authorized=False, timeout_seconds=15):
        if explicitly_authorized is not True:
            raise RuntimeError("Paid transport requires explicit technical authorization")
        if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 30:
            raise ValueError("Invalid timeout")
        self.timeout_seconds = timeout_seconds
        self._attempted = False

    def __call__(self, payload):
        if self._attempted:
            raise RuntimeError("One-shot transport already attempted; no retry")
        self._attempted = True  # consume attempt before reading secrets or network I/O
        if not isinstance(payload, dict) or set(payload) != {
            "model", "instructions", "input", "store", "max_output_tokens"
        }:
            raise ValueError("Unexpected API payload")
        if payload["model"] != "gpt-4.1-mini" or payload["store"] is not False or payload["max_output_tokens"] != 250:
            raise ValueError("Model or output limits not approved")
        # Validate exact content before reading credentials or making a request.
        # A caller-controlled synthetic flag is not a privacy boundary.
        require_fixed_pilot_input(payload["input"])
        if payload["instructions"] != DEFAULT_INSTRUCTIONS:
            raise ValueError("Only fixed reviewed instructions allowed")
        key = os.environ.get("OPENAI_API_KEY", "")
        if not key or not key.startswith("sk-"):
            raise RuntimeError("Backend API credential unavailable")
        request = Request(
            ENDPOINT,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
            method="POST",
        )
        # Never log request, response, credential, or exception body.
        try:
            with build_opener(NoRedirects()).open(request, timeout=self.timeout_seconds) as response:
                if response.status != 200:
                    raise RuntimeError("OpenAI transport returned non-success status")
                raw = response.read(131073)
        except Exception:
            raise RuntimeError("OpenAI outcome uncertain; no automatic retry") from None
        if len(raw) > 131072:
            raise RuntimeError("OpenAI response too large")
        try:
            return json.loads(raw)
        except (UnicodeError, ValueError):
            raise RuntimeError("Invalid OpenAI response") from None

