"""Six-front readiness stays MOCK-only and never reveals clinical text."""
from copy import deepcopy
import unittest

from nexus_adaptacao.six_fronts_demo_gate import assess_six_fronts_fictional_demo


def five():
    return {
        "mode": "offline_fictional_preflight",
        "real_pilot_authorized": False,
        "requires_human_approval": True,
        "provider_actions": 0,
        "appointments_created": 0,
        "patients_invoiced": 0,
        "mock_demo_blockers": [],
        "fictional_demo_may_be_presented_for_human_review": True,
    }


def view():
    summary = {
        "motivo": "Dado fictício confidencial sobre dor no ombro",
        "retorno": "Não",
        "exames": "Ultrassom fictício",
    }
    return {
        "demo_only": True,
        "status": "pronto",
        "coleta_pendente": [],
        "resumo_whatsapp": dict(summary),
        "painel": {
            "resumo": dict(summary),
            "historico": {"consultas_realizadas": 3},
            "observacoes": [{"conteudo": "Nota secreta médica fictícia"}],
            "convenio": {"operadora": "Exemplo de convênio"},
            "consultas": [],
        },
        "nome_exemplo": "Nome Confidencial Fictício",
        "paciente": "tel+5511999999999",
    }


class SixFrontsMockGateTests(unittest.TestCase):
    def gate(self, *, p=None, v=None):
        return assess_six_fronts_fictional_demo(
            five_front_preflight=p if p is not None else five(),
            clinician_briefing_view=v if v is not None else view())

    def test_ready_fictional_briefing_all_six_fronts(self):
        x=self.gate()
        self.assertTrue(x["fictional_six_front_demo_ready_for_human_review"])
        self.assertTrue(x["essential_clinician_briefing_complete"])
        self.assertEqual(len(x["six_fronts"]),6)
        self.assertIn("patient_professional_experience",x["six_fronts"])

    def test_even_ready_demo_never_authorizes_real_use(self):
        x=self.gate()
        self.assertFalse(x["real_pilot_authorized"])
        self.assertTrue(x["human_approval_required"])
        self.assertFalse(x["real_provider_evidence_verified"])
        self.assertEqual(x["messages_sent"],0)
        self.assertEqual(x["google_calendar_writes"],0)
        self.assertEqual(x["invoices_issued"],0)

    def test_ready_report_never_leaks_medical_or_contact_content(self):
        x=self.gate()
        report=repr(x)
        for secret in ("Dado fictício confidencial", "Ultrassom fictício",
                       "Nota secreta médica", "Nome Confidencial",
                       "tel+5511999999999","Exemplo de convênio"):
            self.assertNotIn(secret,report)
        self.assertFalse(x["clinical_reason_or_exam_text_included"])

    def test_missing_reason_blocks_demo(self):
        v=view()
        v["painel"]["resumo"]["motivo"]=""
        v["resumo_whatsapp"]["motivo"]=""
        x=self.gate(v=v)
        self.assertFalse(x["essential_clinician_briefing_complete"])
        self.assertIn("briefing_requires_essential_patient_answers",x["blockers"])

    def test_yes_without_exam_names_blocks_demo(self):
        v=view()
        v["coleta_pendente"]=["Quais exames você pretende apresentar?"]
        v["resumo_whatsapp"]=None
        v["status"]="aguardando_informacoes"
        v["painel"]["resumo"]["exames"]=None
        x=self.gate(v=v)
        self.assertFalse(x["fictional_six_front_demo_ready_for_human_review"])
        self.assertIn("briefing_requires_essential_patient_answers",x["blockers"])
        self.assertNotIn("Quais exames você pretende apresentar?",repr(x))

    def test_unknown_first_or_return_blocks_demo(self):
        v=view()
        v["painel"]["resumo"]["retorno"]="A confirmar"
        v["resumo_whatsapp"]["retorno"]="A confirmar"
        x=self.gate(v=v)
        self.assertFalse(x["essential_clinician_briefing_complete"])

    def test_falsely_ready_yes_without_exam_names_is_rejected(self):
        v=view()
        v["painel"]["resumo"]["exames"]="Sim, tenho exames"
        v["resumo_whatsapp"]["exames"]="Sim, tenho exames"
        x=self.gate(v=v)
        self.assertFalse(x["essential_clinician_briefing_complete"])
        self.assertFalse(x["fictional_six_front_demo_ready_for_human_review"])
        self.assertNotIn("Sim, tenho exames",repr(x))

    def test_boolean_cannot_pretend_to_be_zero_provider_actions(self):
        p=five()
        p["provider_actions"]=False
        with self.assertRaises(ValueError):
            self.gate(p=p)

    def test_mismatched_whatsapp_summary_blocks(self):
        v=view()
        v["resumo_whatsapp"]["exames"]="Exame não corresponde"
        x=self.gate(v=v)
        self.assertIn("briefing_requires_essential_patient_answers",x["blockers"])

    def test_history_embedded_in_briefing_blocks(self):
        v=view()
        v["painel"]["resumo"]["historico"]={"consultas_realizadas":100}
        x=self.gate(v=v)
        self.assertFalse(x["briefing_exactly_three_fields"])
        self.assertIn("briefing_privacy_separation_invalid",x["blockers"])

    def test_history_tab_missing_blocks(self):
        v=view()
        del v["painel"]["historico"]
        x=self.gate(v=v)
        self.assertIn("briefing_privacy_separation_invalid",x["blockers"])

    def test_separate_notes_tab_missing_blocks(self):
        v=view()
        del v["painel"]["observacoes"]
        x=self.gate(v=v)
        self.assertFalse(x["clinical_history_is_in_separate_panel_area"])

    def test_extra_patient_name_in_short_summary_blocks(self):
        v=view()
        v["resumo_whatsapp"]["nome"]="Dados privados fictícios"
        x=self.gate(v=v)
        self.assertIn("briefing_privacy_separation_invalid",x["blockers"])
        self.assertNotIn("Dados privados fictícios",repr(x))

    def test_incomplete_five_fronts_blocks_even_if_briefing_ready(self):
        p=five()
        p["mock_demo_blockers"]=["financial_review_required"]
        p["fictional_demo_may_be_presented_for_human_review"]=False
        x=self.gate(p=p)
        self.assertFalse(x["fictional_six_front_demo_ready_for_human_review"])
        self.assertIn("financial_review_required",x["blockers"])
        self.assertTrue(x["essential_clinician_briefing_complete"])

    def test_inconsistent_five_front_ready_claim_is_blocked(self):
        p=five()
        p["mock_demo_blockers"]=["no_mock_slots"]
        x=self.gate(p=p)
        self.assertIn("inconsistent_preflight_claim",x["blockers"])
        self.assertFalse(x["fictional_six_front_demo_ready_for_human_review"])

    def test_partial_five_front_preflight_is_rejected(self):
        with self.assertRaises(ValueError):
            self.gate(p={"mode":"offline_fictional_preflight"})

    def test_report_claiming_real_pilot_authorized_is_rejected(self):
        p=five()
        p["real_pilot_authorized"]=True
        with self.assertRaises(ValueError):
            self.gate(p=p)

    def test_report_claiming_real_provider_actions_is_rejected(self):
        p=five()
        p["provider_actions"]=1
        with self.assertRaises(ValueError):
            self.gate(p=p)

    def test_untrusted_blocker_text_cannot_leak_through_report(self):
        p=five()
        p["mock_demo_blockers"]=["patient:medical-secret"]
        with self.assertRaises(ValueError):
            self.gate(p=p)

    def test_nonfictional_clinician_view_is_rejected(self):
        v=view()
        v["demo_only"]=False
        with self.assertRaises(ValueError):
            self.gate(v=v)

    def test_invalid_clinical_status_is_rejected(self):
        v=view()
        v["status"]="real_patient_ready"
        with self.assertRaises(ValueError):
            self.gate(v=v)

    def test_pending_questions_never_emerge_in_audit_output(self):
        v=view()
        v["coleta_pendente"]=["Segredo médico paciente x"]
        x=self.gate(v=v)
        self.assertFalse(x["fictional_six_front_demo_ready_for_human_review"])
        self.assertNotIn("Segredo médico",repr(x))

    def test_immutable_input_objects_not_altered(self):
        p,v=five(),view()
        before=deepcopy((p,v))
        self.gate(p=p,v=v)
        self.assertEqual((p,v),before)


if __name__ == "__main__":
    unittest.main()
