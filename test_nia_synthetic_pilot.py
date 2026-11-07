"""Synthetic-only end-to-end contract tests; no network, database or WhatsApp."""
import unittest
from nia_openai_adapter import NIAOpenAI
from nia_pilot_bridge import prepare_pilot_response

def synthetic_transport(payload):
    assert payload["store"] is False
    return {"status":"completed","output":[{"type":"message","content":[{"type":"output_text","text":"Olá! Posso explicar como funciona o atendimento."}]}]}

class SyntheticPilotTests(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        def fake(payload):
            self.calls.append(payload)
            return synthetic_transport(payload)
        self.adapter=NIAOpenAI(enabled=True, transport=fake)

    def test_general_question_produces_unsent_draft(self):
        result=prepare_pilot_response("Olá, como funciona o atendimento?", adapter=self.adapter, consent=True)
        self.assertEqual(result["kind"],"text_draft")
        self.assertFalse(result["send_performed"])
        self.assertFalse(result["booking_performed"])
        self.assertEqual(len(self.calls),1)

    def test_scheduling_does_not_reach_model(self):
        result=prepare_pilot_response("Preciso remarcar consulta", adapter=self.adapter, consent=True)
        self.assertEqual(result["kind"],"handoff")
        self.assertEqual(len(self.calls),0)

    def test_sensitive_content_does_not_reach_model(self):
        result=prepare_pilot_response("Meu diagnóstico mudou", adapter=self.adapter, consent=True)
        self.assertEqual(result["kind"],"handoff")
        self.assertEqual(len(self.calls),0)

    def test_no_consent_does_not_reach_model(self):
        result=prepare_pilot_response("Olá", adapter=self.adapter, consent=False)
        self.assertEqual(result["kind"],"handoff")
        self.assertEqual(len(self.calls),0)

    def test_disabled_adapter_falls_back(self):
        result=prepare_pilot_response("Olá", adapter=NIAOpenAI(transport=synthetic_transport), consent=True)
        self.assertEqual(result["kind"],"handoff")

    def test_real_data_gate(self):
        result=prepare_pilot_response("Olá", adapter=self.adapter, consent=True, synthetic_only=False)
        self.assertEqual(result["kind"],"handoff")
        self.assertEqual(len(self.calls),0)

if __name__=="__main__":
    unittest.main()
