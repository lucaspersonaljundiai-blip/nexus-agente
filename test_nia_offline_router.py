import unittest
from nia_offline_router import route_text

class Stub:
    def __init__(self, answer="Olá!"): self.answer=answer; self.calls=0
    def reply(self, message): self.calls+=1; return self.answer

class RouterTests(unittest.TestCase):
    def test_agenda_never_calls_model(self):
        stub=Stub()
        result=route_text("Quero remarcar minha consulta", adapter=stub, consent=True)
        self.assertTrue(result.requires_authorized_workflow)
        self.assertEqual(stub.calls, 0)
        self.assertFalse(result.booking_performed)
    def test_no_consent_no_model(self):
        stub=Stub()
        result=route_text("Olá", adapter=stub)
        self.assertEqual(result.status, "human_required")
        self.assertEqual(stub.calls, 0)
    def test_draft_only(self):
        stub=Stub()
        result=route_text("Olá", adapter=stub, consent=True)
        self.assertEqual(result.status, "draft_only")
        self.assertFalse(result.sent)
        self.assertEqual(stub.calls, 1)
    def test_real_data_gate(self):
        stub=Stub()
        self.assertEqual(route_text("Olá", adapter=stub, consent=True, synthetic_only=False).status, "human_required")
        self.assertEqual(stub.calls, 0)
    def test_model_failure_fallback(self):
        class Broken:
            def reply(self, message): raise TimeoutError()
        self.assertEqual(route_text("Olá", adapter=Broken(), consent=True).status, "human_required")
    def test_accented_scheduling_request(self):
        stub=Stub()
        result=route_text("Você tem horários disponíveis?", adapter=stub, consent=True)
        self.assertTrue(result.requires_authorized_workflow)
        self.assertEqual(stub.calls, 0)
    def test_sensitive_medical_request_never_calls_model(self):
        stub=Stub()
        result=route_text("Meu exame deu alterado", adapter=stub, consent=True)
        self.assertEqual(result.status, "human_required")
        self.assertEqual(stub.calls, 0)
    def test_model_cannot_claim_booking(self):
        stub=Stub("Sua consulta está confirmada.")
        result=route_text("Olá", adapter=stub, consent=True)
        self.assertEqual(result.status, "human_required")
        self.assertFalse(result.booking_performed)
        self.assertFalse(result.sent)
    def test_model_cannot_claim_cancellation(self):
        stub=Stub("Seu horário foi cancelado.")
        result=route_text("Olá", adapter=stub, consent=True)
        self.assertEqual(result.status, "human_required")
    def test_invalid_message(self):
        with self.assertRaises(ValueError): route_text(" ")
if __name__ == "__main__": unittest.main()
