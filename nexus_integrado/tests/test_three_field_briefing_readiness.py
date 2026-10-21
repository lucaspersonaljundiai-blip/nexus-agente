"""Three-field physician briefing: asking for named exams, no extra tabs leaked.

All values are synthetic; never processes real patient records or WhatsApp.
"""
import unittest
from nexus_adaptacao.briefing_contract import professional_briefing


def record(*, kind="retorno", has_exams=True, exams=None, **extras):
    return {"motivo_consulta":"Dor fictícia no joelho",
            "tipo_consulta":kind,"possui_exames":has_exams,
            "quais_exames":["Ultrassom do joelho"] if exams is None and has_exams else
                           ([] if exams is None else exams),
            **extras}


class ThreeFieldBriefingReadinessTests(unittest.TestCase):
    def test_01_named_exam_retained_when_complete(self):
        out=professional_briefing(record(),require_complete=True)
        self.assertEqual(out["quais_exames"],["Ultrassom do joelho"])

    def test_02_first_appointment_is_complete(self):
        out=professional_briefing(record(kind="primeira_consulta",
                                         has_exams=False),require_complete=True)
        self.assertEqual(out["tipo_consulta"],"primeira_consulta")
        self.assertEqual(out["quais_exames"],[])

    def test_03_known_no_exams_is_complete(self):
        self.assertFalse(professional_briefing(record(has_exams=False),
                                               require_complete=True)["possui_exames"])

    def test_04_unknown_first_or_return_is_not_ready(self):
        with self.assertRaises(ValueError):
            professional_briefing(record(kind="nao_informado"),require_complete=True)

    def test_05_unknown_exam_answer_is_not_ready(self):
        with self.assertRaises(ValueError):
            professional_briefing(record(has_exams=None),require_complete=True)

    def test_06_partial_fields_may_be_retained_for_collection_only(self):
        out=professional_briefing(record(kind="nao_informado",has_exams=None))
        self.assertIsNone(out["possui_exames"])
        self.assertEqual(out["tipo_consulta"],"nao_informado")

    def test_07_literal_sim_not_an_exam_name(self):
        for word in ("sim","Sim", " SIM! ", "tenho exames", "Tenho exame",
                     "vou levar exames","Vou apresentar exames"):
            with self.subTest(word=word),self.assertRaises(ValueError):
                professional_briefing(record(exams=[word]))

    def test_21_punctuated_bare_confirmation_is_not_exam_name(self):
        for word in ("Sim, tenho exames", "Sim: tenho exame!", "Tenho uns exames",
                     "Vou levar alguns exames", "Vou apresentar alguns exames"):
            with self.subTest(word=word), self.assertRaises(ValueError):
                professional_briefing(record(exams=[word]),require_complete=True)

    def test_22_punctuated_denial_cannot_claim_named_exams(self):
        for word in ("Não tenho exames", "Não possuo exames",
                     "Não vou levar exames"):
            with self.subTest(word=word), self.assertRaises(ValueError):
                professional_briefing(record(exams=[word]),require_complete=True)

    def test_08_uncertain_exam_answer_rejected(self):
        for word in ("talvez","A confirmar","Não sei","nao sei"):
            with self.subTest(word=word),self.assertRaises(ValueError):
                professional_briefing(record(exams=[word]))

    def test_09_claim_no_exam_conflicts_with_true_boolean(self):
        for word in ("não", "nao", "nenhum", "sem exames"):
            with self.subTest(word=word),self.assertRaises(ValueError):
                professional_briefing(record(exams=[word]))

    def test_10_multiple_named_exams_are_preserved(self):
        out=professional_briefing(record(
            exams=["Raio-X do joelho","Ressonância magnética"]),
            require_complete=True)
        self.assertEqual(len(out["quais_exames"]),2)

    def test_11_privacy_whitelist_returns_exactly_four_internal_keys(self):
        out=professional_briefing(record(
            notes="NOTA PRIVADA", history="HISTÓRICO PRIVADO",
            contact="5511999000000",insurance="DADO ADMINISTRATIVO"),
            require_complete=True)
        self.assertEqual(set(out),{"motivo_consulta","tipo_consulta",
                                   "possui_exames","quais_exames"})
        for hidden in ("NOTA PRIVADA","HISTÓRICO PRIVADO","5511999000000",
                       "DADO ADMINISTRATIVO"):
            self.assertNotIn(hidden,repr(out))

    def test_12_no_extra_fields_in_default_brief(self):
        out=professional_briefing(record(external_field="PRIVADO"))
        self.assertNotIn("external_field",out)

    def test_13_invalid_complete_switch_rejected(self):
        for flag in (1,0,None,"true",[],{}):
            with self.subTest(flag=repr(flag)),self.assertRaises(ValueError):
                professional_briefing(record(),require_complete=flag)

    def test_14_empty_reason_rejected_even_if_other_fields_complete(self):
        data=record()
        data["motivo_consulta"]=" "
        with self.assertRaises(ValueError):
            professional_briefing(data,require_complete=True)

    def test_15_exam_list_empty_when_has_exam_true_rejected(self):
        with self.assertRaises(ValueError):
            professional_briefing(record(exams=[]),require_complete=True)

    def test_16_numeric_exam_name_rejected(self):
        with self.assertRaises(ValueError):
            professional_briefing(record(exams=[123]),require_complete=True)

    def test_17_patient_contact_not_reflected_in_error(self):
        data=record(exams=["sim"],patient_phone="5511999999999")
        with self.assertRaises(ValueError) as caught:
            professional_briefing(data,require_complete=True)
        self.assertNotIn("5511999999999",str(caught.exception))

    def test_18_false_exam_boolean_cannot_keep_description(self):
        with self.assertRaises(ValueError):
            professional_briefing(record(has_exams=False,exams=["Ultrassom"]),
                                  require_complete=True)

    def test_19_missing_fields_refused(self):
        data=record()
        del data["motivo_consulta"]
        with self.assertRaises(ValueError):
            professional_briefing(data,require_complete=True)

    def test_20_ready_brief_is_deterministic(self):
        out1=professional_briefing(record(),require_complete=True)
        out2=professional_briefing(record(),require_complete=True)
        self.assertEqual(out1,out2)


if __name__=="__main__":
    unittest.main()
