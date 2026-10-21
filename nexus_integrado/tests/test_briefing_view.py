import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

from nexus_adaptacao.patient_history import PatientHistoryStore, HistoryPrincipal
from nexus_adaptacao.briefing_view import build_briefing_view

T = timezone(timedelta(hours=-3))

def d(day, hour):
    return datetime(2026, 10, day, hour, tzinfo=T)


class BriefingViewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.s = PatientHistoryStore(Path(self.tmp.name) / 'history.db')
        self.reception = HistoryPrincipal('clinica_a', 'scheduler')
        self.doc = HistoryPrincipal('clinica_a', 'clinician')
        self.other = HistoryPrincipal('clinica_b', 'clinician')
        self.s.book(self.reception, event_ref='b1', appointment_ref='c1',
                    patient_ref='p1', professional_ref='med1', specialty='medicina',
                    visit_kind='primeira_consulta', payment_mode='convenio',
                    insurer='Convenio Exemplo', starts_at=d(5, 10),
                    ends_at=d(5, 11), occurred_at=d(1, 9))
        self.s.change(self.reception, event_ref='done', appointment_ref='c1',
                      occurred_at=d(5, 12), actor='clinica', action='realizacao')
        self.s.book(self.reception, event_ref='b2', appointment_ref='c2',
                    patient_ref='p1', professional_ref='med1', specialty='medicina',
                    visit_kind='retorno', return_of_ref='c1', payment_mode='convenio',
                    insurer='Convenio Exemplo', starts_at=d(22, 14),
                    ends_at=d(22, 15), occurred_at=d(6, 9))

    def context(self, kind, content, entry_ref):
        return self.s.record_context(self.reception, entry_ref=entry_ref,
                     appointment_ref='c2', occurred_at=d(20, 10),
                     kind=kind, content=content)

    def test_asks_reason_and_exams_when_missing(self):
        out = build_briefing_view(self.s, self.doc, 'c2')
        self.assertEqual(out['status'], 'aguardando_informacoes')
        self.assertIsNone(out['resumo_whatsapp'])
        self.assertEqual(len(out['coleta_pendente']), 2)

    def test_yes_requires_exam_names(self):
        self.context('motivo_informado', 'Acompanhamento', 'm1')
        self.context('exames_previstos', 'Sim', 'x1')
        out = build_briefing_view(self.s, self.doc, 'c2')
        self.assertIsNone(out['resumo_whatsapp'])
        self.assertIn('Quais exames você pretende apresentar?', out['coleta_pendente'])

    def test_named_exams_create_short_briefing(self):
        self.context('motivo_informado', 'Dor no joelho', 'm1')
        self.context('exames_previstos', 'Raio-X e ultrassom', 'x1')
        out = build_briefing_view(self.s, self.doc, 'c2')
        self.assertEqual(out['status'], 'pronto')
        self.assertEqual(out['resumo_whatsapp']['motivo'], 'Dor no joelho')
        self.assertEqual(out['resumo_whatsapp']['exames'], 'Raio-X e ultrassom')
        self.assertEqual(out['resumo_whatsapp']['retorno'], 'Sim')
        self.assertEqual(set(out['painel']), {'resumo', 'historico', 'consultas', 'alteracoes',
                         'exames', 'convenio', 'observacoes'})
        self.assertEqual(set(out['painel']['resumo']), {'motivo', 'retorno', 'exames'})

    def test_explicit_no_exams_does_not_request_names(self):
        self.context('motivo_informado', 'Retorno de rotina', 'm1')
        self.context('exames_previstos', 'Não vou apresentar exames', 'x1')
        out = build_briefing_view(self.s, self.doc, 'c2')
        self.assertEqual(out['resumo_whatsapp']['exames'], 'Não')
        self.assertEqual(out['coleta_pendente'], [])

    def test_ambiguous_yes_with_no_exam_names_requires_follow_up(self):
        for phrase in ('Tenho exames', 'Sim, tenho exames',
                       'Vou levar exames', 'Vou apresentar alguns exames',
                       'Tenho uns exames'):
            with self.subTest(phrase=phrase):
                # Only the most recent patient statement is considered.
                self.context('motivo_informado', 'Acompanhamento', 'm-' +
                             str(len(phrase)) + phrase.replace(' ', '_')[:40])
                self.context('exames_previstos', phrase,
                             'exam-' + phrase.replace(' ', '_')[:40])
                out = build_briefing_view(self.s, self.doc, 'c2')
                self.assertIsNone(out['resumo_whatsapp'])
                self.assertEqual(out['status'], 'aguardando_informacoes')
                self.assertIn('Quais exames você pretende apresentar?',
                              out['coleta_pendente'])
                self.assertIsNone(out['painel']['resumo']['exames'])

    def test_uncertain_exam_answers_are_not_presented_as_exam_types(self):
        self.context('motivo_informado', 'Acompanhamento', 'reason-uncertain')
        for phrase in ('Talvez', 'Não sei', 'Ainda não sei', 'A confirmar',
                       'Preciso verificar'):
            with self.subTest(phrase=phrase):
                self.context('exames_previstos', phrase,
                             'uncertain-' + phrase.replace(' ', '_'))
                out = build_briefing_view(self.s, self.doc, 'c2')
                self.assertIsNone(out['resumo_whatsapp'])
                self.assertIsNone(out['painel']['resumo']['exames'])
                self.assertIn(
                    'Você tem algum exame para apresentar ao profissional?',
                    out['coleta_pendente'])

    def test_briefing_summary_has_exactly_three_fields_even_with_history(self):
        self.context('motivo_informado', 'Dores nas costas', 'm-summary')
        self.context('exames_previstos', 'Ressonância magnética', 'e-summary')
        self.s.record_context(
            self.doc, entry_ref='note-summary', appointment_ref='c1',
            occurred_at=d(5, 12), kind='observacao_retorno',
            content='Informação restrita ao histórico',
            source='profissional')
        out = build_briefing_view(self.s, self.doc, 'c2')
        self.assertEqual(set(out['resumo_whatsapp']), {'motivo','retorno','exames'})
        self.assertEqual(set(out['painel']['resumo']), {'motivo','retorno','exames'})
        self.assertEqual(out['painel']['historico']['consultas_realizadas'], 1)
        self.assertNotIn('historico', out['painel']['resumo'])
        self.assertNotIn('Informação restrita ao histórico',
                         str(out['painel']['resumo']))
        self.assertEqual(len(out['painel']['observacoes']), 1)

    def test_specific_exam_names_remain_in_briefing(self):
        self.context('motivo_informado', 'Dor no ombro', 'reason-specific')
        self.context('exames_previstos', 'Ultrassom e raio-X', 'exam-specific')
        out = build_briefing_view(self.s, self.doc, 'c2')
        self.assertEqual(out['resumo_whatsapp']['exames'], 'Ultrassom e raio-X')
        self.assertEqual(out['coleta_pendente'], [])

    def test_history_counts_do_not_double_count_reschedules(self):
        self.s.change(self.reception, event_ref='move', appointment_ref='c2',
                      occurred_at=d(7, 10), actor='paciente', action='remarcacao',
                      starts_at=d(23, 14), ends_at=d(23, 15))
        out = build_briefing_view(self.s, self.doc, 'c2')
        hist = out['painel']['historico']
        self.assertEqual(hist['consultas_realizadas'], 1)
        self.assertEqual(hist['consultas_reagendadas'], 1)
        self.assertEqual(len(out['painel']['consultas']), 2)

    def test_physician_observations_from_previous_visits(self):
        self.s.record_context(self.doc, entry_ref='note1', appointment_ref='c1',
                occurred_at=d(5, 12), kind='observacao_retorno',
                content='Conversar sobre exames na volta', source='profissional')
        out = build_briefing_view(self.s, self.doc, 'c2')
        self.assertEqual(len(out['painel']['observacoes']), 1)
        self.assertIn('exames', out['painel']['observacoes'][0]['conteudo'])
        self.assertNotIn('observacoes', out.get('resumo_whatsapp') or {})

    def test_reception_cannot_read_briefing(self):
        with self.assertRaises(PermissionError):
            build_briefing_view(self.s, self.reception, 'c2')

    def test_other_clinic_cannot_read_briefing(self):
        with self.assertRaises(LookupError):
            build_briefing_view(self.s, self.other, 'c2')

    def test_prior_exam_not_mistaken_for_current_exam(self):
        self.s.record_context(self.reception, entry_ref='prev', appointment_ref='c1',
                      occurred_at=d(2, 9), kind='exames_previstos',
                      content='Raio-X antigo')
        self.context('motivo_informado', 'Retorno', 'm1')
        out = build_briefing_view(self.s, self.doc, 'c2')
        self.assertIsNone(out['resumo_whatsapp'])
        self.assertIn('Você tem algum exame para apresentar ao profissional?', out['coleta_pendente'])

    def test_observacoes_do_not_pollute_short_briefing(self):
        self.context('motivo_informado', 'Retorno', 'm1')
        self.context('exames_previstos', 'Ultrassom', 'x1')
        self.s.record_context(self.doc, entry_ref='note1', appointment_ref='c1',
                              occurred_at=d(5, 12), kind='observacao_retorno',
                              content='nota sigilosa', source='profissional')
        out = build_briefing_view(self.s, self.doc, 'c2')
        self.assertNotIn('nota sigilosa', str(out['resumo_whatsapp']))


if __name__ == '__main__':
    unittest.main()
