import unittest
from nia_openai_adapter import NIAOpenAI

class NIAAdapterTests(unittest.TestCase):
    def test_disabled(self):
        with self.assertRaises(RuntimeError):
            NIAOpenAI().reply("Olá")

    def test_mock_reply(self):
        calls = []
        def fake(payload):
            calls.append(payload)
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "Olá, posso ajudar com horários."}]}]}
        result = NIAOpenAI(enabled=True, transport=fake).reply("Quero agendar")
        self.assertIn("horários", result)
        self.assertFalse(calls[0]["store"])

    def test_reject_oversized_input(self):
        with self.assertRaises(ValueError):
            NIAOpenAI(enabled=True, transport=lambda _: {}).reply("x" * 4001)

if __name__ == "__main__":
    unittest.main()
