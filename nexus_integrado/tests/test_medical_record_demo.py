"""Isolamento do prontuário facultativo no painel LOCAL do médico.

Somente pacientes 100% fictícios. Jamais executar com dados reais.
"""
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone

from nexus_adaptacao.patient_history import HistoryPrincipal, PatientHistoryStore
from nexus_adaptacao.briefing_view import build_briefing_view

BR = timezone(timedelta(hours=-3))

def dt(day,hour):
    return datetime(2026,10,day,hour,tzinfo=BR)


class MedicalRecordDemoTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store=PatientHistoryStore(Path(temp.name)/"fake_history.sqlite")
        self.reception=HistoryPrincipal("clinica_fake","scheduler")
        self.doctor=HistoryPrincipal("clinica_fake","clinician")
        self.another=HistoryPrincipal("other_fake","clinician")
        self.store.book(
            self.reception,event_ref="event_one",appointment_ref="appt_one",
            patient_ref="fake_patient",professional_ref="fake_clinician",
            specialty="odontologia",visit_kind="primeira_consulta",
            payment_mode="particular",starts_at=dt(23,10),ends_at=dt(23,11),
            occurred_at=dt(22,9))
        self.store.record_context(self.reception,entry_ref="fake_reason",
            appointment_ref="appt_one",occurred_at=dt(22,10),
            kind="motivo_informado",content="avaliacao ficticia",source="paciente")
        self.store.record_context(self.reception,entry_ref="fake_exams",
            appointment_ref="appt_one",occurred_at=dt(22,10),
            kind="exames_previstos",content="nao tenho exames",source="paciente")

    def test_prontuario_optional_and_empty_at_first(self):
        view=build_briefing_view(self.store,self.doctor,"appt_one")
        self.assertTrue(view["painel"]["prontuario"]["opcional"])
        self.assertEqual(view["painel"]["prontuario"]["registros"],[])
        self.assertEqual(view["resumo_whatsapp"]["motivo"],"avaliacao ficticia")

    def test_only_clinician_appends_and_other_tabs_unchanged(self):
        self.assertTrue(self.store.record_context(
            self.doctor, entry_ref="note_one",appointment_ref="appt_one",
            occurred_at=dt(23,9),kind="nota_prontuario",
            content="Evolucao ficticia para demonstracao",source="profissional"))
        view=build_briefing_view(self.store,self.doctor,"appt_one")
        self.assertEqual(len(view["painel"]["prontuario"]["registros"]),1)
        self.assertEqual(view["painel"]["observacoes"],[])
        self.assertEqual(view["resumo_whatsapp"],{
            "motivo":"avaliacao ficticia","retorno":"Não","exames":"Não"
        })
        self.assertNotIn("Evolucao ficticia",str(view["resumo_whatsapp"]))
        self.assertNotIn("prontuario",str(view["resumo_whatsapp"]).lower())

    def test_reception_cannot_write_record(self):
        for source in ("paciente","profissional"):
            with self.subTest(source=source), self.assertRaises(PermissionError):
                self.store.record_context(
                    self.reception,entry_ref="unapproved_"+source,
                    appointment_ref="appt_one",occurred_at=dt(23,9),
                    kind="nota_prontuario",content="nao autorizado",source=source)

    def test_cross_clinic_read_and_write_denied(self):
        with self.assertRaises(LookupError):
            build_briefing_view(self.store,self.another,"appt_one")
        with self.assertRaises(LookupError):
            self.store.record_context(
                self.another,entry_ref="cross_clinic",appointment_ref="appt_one",
                occurred_at=dt(23,9),kind="nota_prontuario",
                content="nao autorizado",source="profissional")

    def test_append_only_and_deduplication(self):
        args=dict(appointment_ref="appt_one",occurred_at=dt(23,9),
                  kind="nota_prontuario",content="Primeira nota ficticia",
                  source="profissional")
        self.assertTrue(self.store.record_context(
            self.doctor,entry_ref="note_a",**args))
        self.assertFalse(self.store.record_context(
            self.doctor,entry_ref="note_a",**args))
        self.assertTrue(self.store.record_context(
            self.doctor,entry_ref="note_b",**dict(args,content="Segunda nota ficticia")))
        record=build_briefing_view(self.store,self.doctor,"appt_one")["painel"]["prontuario"]
        self.assertEqual(len(record["registros"]),2)


if __name__=="__main__":
    unittest.main()
