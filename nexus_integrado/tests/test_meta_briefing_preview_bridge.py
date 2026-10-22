"""Integração fictícia do parser Meta assinado ao fluxo de três perguntas."""
import hashlib
import hmac
import json
import unittest

from nexus_adaptacao.meta_briefing_preview_bridge import (
    preview_signed_meta_briefing,
)
from nexus_adaptacao.whatsapp_briefing_lab import start_briefing

SECRET = b"fictional-meta-demo-secret-long-enough-000"
PHONE = "1368227223044885"
SENDER = "5511999991111"
CLINIC = "nexus-lab"


def signed(text, *, sender=SENDER, phone=PHONE):
    body = json.dumps({
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "metadata": {"phone_number_id": phone},
            "messages": [{"type": "text", "from": sender,
                          "text": {"body": text}}],
        }}]}],
    }, separators=(",", ":")).encode()
    sig = "sha256=" + hmac.new(SECRET, body, hashlib.sha256).hexdigest()
    return body, sig


def preview(text, state=None, **kwargs):
    body, sig = signed(text, **kwargs)
    return preview_signed_meta_briefing(body, sig, secret=SECRET,
                                      clinic_id=CLINIC, test_phone_id=PHONE,
                                      test_sender=SENDER,
                                      state=state or start_briefing().state)


class SignedDentalPreviewTests(unittest.TestCase):
    def test_integracao_simulada_completa(self):
        first = preview("NEXUS DEMO")
        a = preview("avaliacao ficticia", first.state)
        b = preview("1", a.state)
        c = preview("2", b.state)
        self.assertEqual(c.status, "briefing_ready")
        self.assertEqual(c.briefing["tipo_consulta"], "primeira_consulta")
        self.assertEqual(c.messages_sent, 0)
        self.assertEqual(c.calendar_writes, 0)

    def test_assinatura_incorreta_bloqueada(self):
        body, sig = signed("NEXUS DEMO")
        with self.assertRaises(PermissionError):
            preview_signed_meta_briefing(body, "sha256=" + "0" * 64,
                secret=SECRET, clinic_id=CLINIC, test_phone_id=PHONE,
                test_sender=SENDER, state=start_briefing().state)

    def test_outro_remetente_bloqueado(self):
        with self.assertRaises(PermissionError):
            preview("NEXUS DEMO", sender="5511999994444")

    def test_outro_numero_de_destino_bloqueado(self):
        with self.assertRaises(PermissionError):
            preview("NEXUS DEMO", phone="111111111111111")

    def test_informacoes_livres_de_paciente_bloqueadas(self):
        with self.assertRaises(ValueError):
            preview("tenho uma doenca e exames pessoais")

    def test_sem_contato_real_ou_agendamento(self):
        turn = preview("NEXUS DEMO")
        self.assertIn("SIMULACAO", turn.reply)
        self.assertEqual(turn.messages_sent, 0)
        self.assertEqual(turn.calendar_writes, 0)


if __name__ == "__main__":
    unittest.main()
