"""Offline-only checks for interactive family-pilot questions.

Run from nexus_integrado:
    python -m unittest discover -s tests -p 'test_family_pilot_buttons.py'
Never accesses Meta, databases, real phone numbers or paid AI.
"""
import json
import unittest

from nexus_adaptacao.family_pilot_buttons import build_reply_payload, resolve_button_choice
from nexus_adaptacao.family_pilot_pg import _parse


def _signed_stage_fixture(button_id: str) -> bytes:
    """Synthetic post-signature fixture; no claim that this is a signed event."""
    return json.dumps({
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"value": {
            "metadata": {"phone_number_id": "1368227223044885"},
            "messages": [{
                "id": "wamid.mock.test.001",
                "from": "5511999999999",
                "type": "interactive",
                "interactive": {"type": "button_reply", "button_reply": {
                    "id": button_id, "title": "Teste"}},
            }],
        }}]}],
    }).encode()


class ButtonTests(unittest.TestCase):
    def test_default_legacy_text_preserved(self):
        body = "E primeira consulta (1) ou retorno (2)?"
        result = build_reply_payload("5511999999999", body)
        self.assertEqual(result["type"], "text")
        self.assertEqual(result["text"]["body"], body)

    def test_real_fictional_prompts_offer_max_three_buttons(self):
        prompts = (
            ("BEM-VINDO A CLINICA FICTICIA. Motivo da consulta: 1. Avaliacao; 2. Limpeza; 3. Revisao.", 3),
            ("E primeira consulta (1) ou retorno (2)?", 2),
            ("Vai apresentar exames? 1. Sim; 2. Nao; 3. Nao sei.", 3),
            ("Qual exame ficticio? 1. Radiografia; 2. Tomografia; 3. Outro.", 3),
            ("Voce escolheu Segunda, 09h - fictício (FICTICIO). Responda CONFIRMAR ou VOLTAR.", 2),
        )
        for prompt, count in prompts:
            with self.subTest(prompt=prompt):
                payload = build_reply_payload("5511999999999", prompt, interactive=True)
                self.assertEqual(payload["type"], "interactive")
                buttons = payload["interactive"]["action"]["buttons"]
                self.assertEqual(len(buttons), count)
                self.assertEqual(len({b["reply"]["id"] for b in buttons}), count)
                self.assertTrue(all(len(b["reply"]["title"]) <= 20 for b in buttons))
                self.assertLessEqual(len(payload["interactive"]["body"]["text"]), 1024)
                json.dumps(payload, ensure_ascii=True).encode("ascii")

    def test_stage_specific_buttons_and_legacy_text(self):
        examples = (
            ("motive", "NX_MOT_2", "2"),
            ("visit", "NX_VIS_1", "1"),
            ("exams", "NX_EXA_3", "3"),
            ("exam_kind", "NX_KIND_2", "2"),
            ("confirm", "NX_CONF_CONFIRMAR", "CONFIRMAR"),
            ("confirm", "NX_CONF_VOLTAR", "VOLTAR"),
        )
        for stage, code, choice in examples:
            with self.subTest(stage=stage, code=code):
                self.assertEqual(resolve_button_choice(stage, code), choice)
                event = _parse(_signed_stage_fixture(code), phone_id="1368227223044885")
                self.assertEqual(resolve_button_choice(stage, event["body"]), choice)
        self.assertEqual(resolve_button_choice("motive", "1"), "1")
        self.assertEqual(resolve_button_choice("confirm", "CONFIRMAR"), "CONFIRMAR")

    def test_old_button_does_not_progress_a_different_stage(self):
        self.assertIsNone(resolve_button_choice("visit", "NX_MOT_1"))
        self.assertIsNone(resolve_button_choice("exams", "NX_VIS_1"))
        self.assertIsNone(resolve_button_choice("idle", "NX_CONF_CONFIRMAR"))
        self.assertIsNone(resolve_button_choice("motive", "NX_UNKNOWN_1"))

    def test_other_messages_keep_text_fallback(self):
        self.assertEqual(build_reply_payload(
            "5511999999999", "SIMULACAO: escolha um horario: 1. SEG09",
            interactive=True)["type"], "text")
        self.assertEqual(build_reply_payload(
            "5511999999999", "x" * 1025, interactive=True)["type"], "text")
        self.assertEqual(build_reply_payload(
            "5511999999999", "MEDICO - AGENDA FICTICIA",
            interactive=True)["type"], "text")
        self.assertRaises(ValueError, build_reply_payload, "5511999999999", "")


if __name__ == "__main__":
    unittest.main()
