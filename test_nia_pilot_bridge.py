import unittest
from nia_pilot_bridge import prepare_pilot_response

class Stub:
    def reply(self, message): return "Olá, como posso ajudar?"

class BridgeTests(unittest.TestCase):
    def test_scheduling_without_menu(self):
        r=prepare_pilot_response("Quero agendar")
        self.assertEqual(r["kind"], "handoff")
        self.assertFalse(r["booking_performed"])
    def test_reject_untrusted_menu(self):
        r=prepare_pilot_response("Quero remarcar", authorized_menu={"kind":"button","does_not_confirm":True,"booking_performed":True,"send_performed":False})
        self.assertEqual(r["kind"], "handoff")
        self.assertNotIn("menu", r)
    def test_self_attested_menu_still_handoffs(self):
        menu={"kind":"button","does_not_confirm":True,"booking_performed":False,"send_performed":False,"buttons":[]}
        r=prepare_pilot_response("Quero agendar", authorized_menu=menu)
        self.assertEqual(r["kind"],"handoff")
        self.assertNotIn("menu", r)
        self.assertFalse(r["send_performed"])
    def test_handoff_never_calls_model(self):
        class NoCall:
            def reply(self, message): raise AssertionError("AI must not receive booking intent")
        r=prepare_pilot_response("Cancelar minha consulta", adapter=NoCall(), consent=True)
        self.assertEqual(r["kind"], "handoff")
        self.assertFalse(r["booking_performed"])
    def test_general_draft(self):
        r=prepare_pilot_response("Olá", adapter=Stub(), consent=True)
        self.assertEqual(r["status"],"draft_only")
        self.assertFalse(r["send_performed"])
    def test_medical_information_is_handoff(self):
        r=prepare_pilot_response("Meu exame está alterado", adapter=Stub(), consent=True)
        self.assertEqual(r["kind"], "handoff")
        self.assertFalse(r["send_performed"])
    def test_no_consent_fallback(self):
        r=prepare_pilot_response("Olá", adapter=Stub())
        self.assertEqual(r["status"],"human_required")
        self.assertEqual(r["kind"],"handoff")

if __name__=="__main__": unittest.main()
