import unittest
from unittest.mock import patch
from nia_openai_adapter import NIAOpenAI

def fake_response(text="Olá, posso ajudar com horários.", status="completed"):
    return {"status": status, "output": [{"type": "message", "content": [
        {"type": "output_text", "text": text}]}]}

class NIAAdapterTests(unittest.TestCase):
    def test_disabled(self):
        with self.assertRaises(RuntimeError):
            NIAOpenAI().reply("Olá")

    def test_mock_reply(self):
        calls = []
        def fake(payload):
            calls.append(payload)
            return fake_response()
        result = NIAOpenAI(enabled=True, transport=fake).reply("Quero agendar")
        self.assertIn("horários", result)
        self.assertFalse(calls[0]["store"])
        self.assertEqual(calls[0]["max_output_tokens"], 250)

    def test_reject_oversized_input(self):
        with self.assertRaises(ValueError):
            NIAOpenAI(enabled=True, transport=lambda _: {}).reply("x" * 4001)

    def test_reject_empty_input(self):
        with self.assertRaises(ValueError):
            NIAOpenAI(enabled=True, transport=lambda _: {}).reply("   ")

    def test_fail_closed_on_incomplete_response(self):
        with self.assertRaises(RuntimeError):
            NIAOpenAI(enabled=True, transport=lambda _: fake_response(status="incomplete")).reply("Oi")

    def test_fail_closed_on_empty_output(self):
        with self.assertRaises(RuntimeError):
            NIAOpenAI(enabled=True, transport=lambda _: {"output": []}).reply("Oi")

    def test_fail_closed_on_invalid_response(self):
        with self.assertRaises(RuntimeError):
            NIAOpenAI(enabled=True, transport=lambda _: None).reply("Oi")

    def test_disabled_never_calls_transport(self):
        def should_not_run(_):
            raise AssertionError("transport called")
        with self.assertRaises(RuntimeError):
            NIAOpenAI(transport=should_not_run).reply("Oi")

    def test_missing_key_prevents_network(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": ""}):
            with self.assertRaisesRegex(RuntimeError, "Missing OPENAI_API_KEY"):
                NIAOpenAI(enabled=True, allow_network=True).reply("Oi", synthetic=True)

    def test_network_requires_separate_permission(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "synthetic-test-only"}):
            with patch("nia_openai_adapter.urlopen", side_effect=AssertionError("network attempted")):
                with self.assertRaisesRegex(RuntimeError, "Network disabled"):
                    NIAOpenAI(enabled=True).reply("Oi", synthetic=True)

    def test_network_permission_must_be_boolean(self):
        with self.assertRaises(ValueError):
            NIAOpenAI(enabled=True, allow_network="true")

    def test_live_transport_requires_synthetic_attestation(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "synthetic-test-only"}):
            with patch("nia_openai_adapter.urlopen", side_effect=AssertionError("network attempted")):
                with self.assertRaisesRegex(RuntimeError, "synthetic input"):
                    NIAOpenAI(enabled=True, allow_network=True).reply("Oi")

    def test_real_patient_mode_rejected(self):
        with self.assertRaises(ValueError):
            NIAOpenAI(enabled=True, synthetic_only=False)

    def test_reject_invalid_instructions(self):
        with self.assertRaises(ValueError):
            NIAOpenAI(enabled=True, transport=lambda _: fake_response()).reply(
                "Oi", system_instruction="")

    def test_missing_status_rejected(self):
        with self.assertRaises(RuntimeError):
            NIAOpenAI(enabled=True, transport=lambda _: {"output": [{"type":"message","content":[{"type":"output_text","text":"Olá"}]}]}).reply("Oi")

    def test_incomplete_message_rejected(self):
        with self.assertRaises(RuntimeError):
            NIAOpenAI(enabled=True, transport=lambda _: {"status":"completed","output":[{"type":"message","status":"incomplete","content":[{"type":"output_text","text":"Olá"}]}]}).reply("Oi")

    def test_malformed_message_content_rejected(self):
        with self.assertRaises(RuntimeError):
            NIAOpenAI(enabled=True, transport=lambda _: {"status":"completed","output":[{"type":"message","content":"Olá"}]}).reply("Oi")

    def test_oversized_model_output_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "draft limit"):
            NIAOpenAI(enabled=True, transport=lambda _: fake_response("a" * 2001)).reply("Oi")

    def test_oversized_instructions_rejected(self):
        with self.assertRaises(ValueError):
            NIAOpenAI(enabled=True, transport=lambda _: fake_response()).reply("Oi", system_instruction="a" * 4001)

    def test_unapproved_model_rejected(self):
        with self.assertRaisesRegex(ValueError, "not approved"):
            NIAOpenAI(enabled=True, model="gpt-4.1")

    def test_invalid_model_rejected(self):
        with self.assertRaises(ValueError):
            NIAOpenAI(model=" ")

    def test_invalid_enabled(self):
        with self.assertRaises(ValueError):
            NIAOpenAI(enabled="true")

if __name__ == "__main__":
    unittest.main()
