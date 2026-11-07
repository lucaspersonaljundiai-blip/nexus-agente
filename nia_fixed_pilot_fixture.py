"""Versioned non-clinical fixture for the first isolated paid rehearsal."""

FIXTURE_ID = "nia-first-call-v1"
FIXED_PILOT_INPUT = "Teste sintético de conectividade. Responda apenas: teste recebido."


def require_fixed_pilot_input(value):
    if type(value) is not str or value != FIXED_PILOT_INPUT:
        raise ValueError("Only the versioned fixed pilot fixture is allowed")
