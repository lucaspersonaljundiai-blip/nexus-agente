"""Testes sem Meta, Render remoto, prontuários, chamadas pagas ou WhatsApp."""
import unittest
from unittest.mock import patch
from io import BytesIO

from nexus_adaptacao import admin_agent


class _Reply:
    status = 200
    def read(self, limit):
        return b"alive"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class AdminAgentTests(unittest.TestCase):
    def test_tickets_categorizados(self):
        a = admin_agent.triage(clinic_id="clinica-1",
                               issue_code="whatsapp_no_receive")
        self.assertEqual(a.priority, "high")
        self.assertEqual(a.component, "whatsapp_receiver")
        self.assertFalse(a.customer_contact_approved)

    def test_urgencia_agenda_e_privacidade(self):
        for code in ("booking_mismatch", "privacy_concern"):
            with self.subTest(code=code):
                a = admin_agent.triage(clinic_id="clinic", issue_code=code,
                                       source="customer")
                self.assertEqual(a.priority, "critical")
                self.assertEqual(a.status, "awaiting_operator")

    def test_entrada_livre_e_escopo_invalido_bloqueados(self):
        for bad in ("outro", "tratamento especifico", ""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                admin_agent.triage(clinic_id="clinic", issue_code=bad)
        with self.assertRaises(ValueError):
            admin_agent.triage(clinic_id="../other", issue_code="app_slow")

    def test_rascunho_sem_envio_direto(self):
        a = admin_agent.triage(clinic_id="clinic", issue_code="client_complaint",
                               source="customer")
        draft = admin_agent.customer_reply_draft(a)
        self.assertTrue(draft["requires_operator_approval"])
        self.assertFalse(draft["outbound_sent"])
        self.assertEqual(draft["messages_sent"], 0)
        self.assertFalse(draft["clinical_records_accessed"])

    def test_painel_nao_inventa_status_de_integracao(self):
        report = admin_agent.operator_report()
        self.assertEqual(report["status"], "operational_module_only")
        self.assertFalse(report["customer_whatsapp_auto_reply_enabled"])
        self.assertTrue(report["monitoring_requires_scheduler"])

    def test_respondendo_nao_e_prova_de_sistemas_ativos(self):
        fake_opener = type("Opener", (), {"open": lambda self, req, timeout: _Reply()})()
        with patch.object(admin_agent, "build_opener", return_value=fake_opener):
            report = admin_agent.health_snapshot()
        self.assertEqual(report["liveness"], "responding")
        self.assertEqual(report["overall_operational"], "not_verified")
        self.assertEqual(report["subsystems"]["google_calendar"], "not_checked")
        self.assertEqual(report["messages_sent"], 0)
        self.assertEqual(report["ai_paid_requests"], 0)

    def test_falha_de_conexao_requer_revisao(self):
        from urllib.error import URLError
        fake_opener = type("Opener", (), {
            "open": lambda self, req, timeout: (_ for _ in ()).throw(URLError("down"))
        })()
        with patch.object(admin_agent, "build_opener", return_value=fake_opener):
            report = admin_agent.health_snapshot()
        self.assertEqual(report["liveness"], "unavailable")
        self.assertTrue(report["alerts"])

    def test_timeout_invalido(self):
        for bad in (0, -1, 100, True):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                admin_agent.health_snapshot(request_timeout_seconds=bad)


if __name__ == "__main__":
    unittest.main()
