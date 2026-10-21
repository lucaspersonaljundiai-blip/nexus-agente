import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

from nexus_adaptacao.patient_history import PatientHistoryStore, HistoryPrincipal, HistoryConflict

T=timezone(timedelta(hours=-3))
def dt(day, hour): return datetime(2026,10,day,hour,tzinfo=T)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'history.db'
        self.s=PatientHistoryStore(self.path)
        self.a=HistoryPrincipal('clinica_a','scheduler')
        self.doc=HistoryPrincipal('clinica_a','clinician')
        self.admin=HistoryPrincipal('clinica_a','clinic_admin')
        self.b=HistoryPrincipal('clinica_b','clinician')

    def booking(self, **override):
        args=dict(event_ref='ev1',appointment_ref='c1',patient_ref='p1',
            professional_ref='med1',specialty='medicina',visit_kind='primeira_consulta',
            payment_mode='convenio',insurer='Convenio Ficticio',insurance_plan='Plano A',
            starts_at=dt(5,10),ends_at=dt(5,11),occurred_at=dt(1,9))
        args.update(override)
        return self.s.book(self.a, **args)

    def test_booking_and_insurer(self):
        self.assertTrue(self.booking())
        a=self.s.timeline(self.a,patient_ref='p1')['appointments'][0]
        self.assertEqual(a['insurer'],'Convenio Ficticio')
        self.assertEqual(a['payment_mode'],'convenio')

    def test_same_booking_idempotent(self):
        self.assertTrue(self.booking())
        self.assertFalse(self.booking())
        self.assertEqual(len(self.s.timeline(self.a,patient_ref='p1')['events']),1)

    def test_duplicate_booking_changed_rejected(self):
        self.booking()
        with self.assertRaises(HistoryConflict):
            self.booking(starts_at=dt(6,10), ends_at=dt(6,11))

    def test_duplicate_appointment_different_event_rejected(self):
        self.booking()
        with self.assertRaises(HistoryConflict): self.booking(event_ref='ev2')

    def test_missing_insurer_rejected(self):
        with self.assertRaises(ValueError): self.booking(insurer=None)

    def test_particular_must_not_have_insurer(self):
        with self.assertRaises(ValueError): self.booking(payment_mode='particular')

    def test_particular_booking(self):
        self.booking(payment_mode='particular',insurer=None,insurance_plan=None)
        self.assertEqual(self.s.timeline(self.a,patient_ref='p1')['appointments'][0]['payment_mode'],'particular')

    def test_mixed_payment_and_plan(self):
        self.booking(payment_mode='misto')
        self.assertEqual(self.s.timeline(self.a,patient_ref='p1')['appointments'][0]['payment_mode'],'misto')

    def test_mixed_payment_followup_particular(self):
        self.booking()
        self.booking(event_ref='ev2',appointment_ref='c2',visit_kind='retorno',
            starts_at=dt(22,14),ends_at=dt(22,15),occurred_at=dt(12,8),
            payment_mode='particular',insurer=None,insurance_plan=None,return_of_ref='c1')
        self.assertEqual(self.s.briefing(self.doc,appointment_ref='c2')['previous_visit']['appointment_ref'],'c1')

    def test_return_other_patient_refused(self):
        self.booking()
        with self.assertRaises(ValueError):
            self.booking(event_ref='ev2',appointment_ref='c2',patient_ref='p2',
                visit_kind='retorno',return_of_ref='c1')

    def test_return_other_clinic_refused(self):
        self.booking()
        with self.assertRaises(LookupError):
            self.s.book(self.b,event_ref='b2',appointment_ref='c2',patient_ref='p1',
              professional_ref='med1',specialty='medicina',visit_kind='retorno',
              payment_mode='particular',starts_at=dt(20,11),ends_at=dt(20,12),
              occurred_at=dt(10,9),return_of_ref='c1')

    def test_reschedule_keeps_original_date_in_event(self):
        self.booking()
        self.s.change(self.a,event_ref='e2',appointment_ref='c1',occurred_at=dt(2,10),
                      actor='paciente',action='remarcacao',starts_at=dt(6,14),ends_at=dt(6,15))
        out=self.s.timeline(self.a,patient_ref='p1')
        self.assertIn('2026-10-05',out['events'][0]['details']['starts_at'])
        self.assertIn('2026-10-05',out['events'][1]['details']['antes'])
        self.assertIn('2026-10-06',out['appointments'][0]['starts_at'])
        self.assertEqual(out['summary']['remarcacoes_solicitadas_paciente'],1)

    def test_reschedule_replay_and_mutated_conflict(self):
        self.booking()
        kw=dict(event_ref='e2',appointment_ref='c1',occurred_at=dt(2,10),
                actor='paciente',action='remarcacao',starts_at=dt(6,14),ends_at=dt(6,15))
        self.assertTrue(self.s.change(self.a,**kw))
        self.assertFalse(self.s.change(self.a,**kw))
        kw['starts_at']=dt(8,14)
        kw['ends_at']=dt(8,15)
        with self.assertRaises(HistoryConflict): self.s.change(self.a,**kw)

    def test_clinic_and_patient_cancellations_distinct(self):
        self.booking()
        self.s.change(self.a,event_ref='e2',appointment_ref='c1',occurred_at=dt(2,10),
                      actor='clinica',action='cancelamento')
        out=self.s.timeline(self.a,patient_ref='p1')
        self.assertEqual(out['summary']['cancelamentos_feitos_clinica'],1)
        self.assertEqual(out['summary']['cancelamentos_solicitados_paciente'],0)

    def test_finalized_booking_cannot_reschedule(self):
        self.booking()
        self.s.change(self.a,event_ref='e2',appointment_ref='c1',occurred_at=dt(5,12),
                      actor='clinica',action='realizacao')
        with self.assertRaises(HistoryConflict):
            self.s.change(self.a,event_ref='e3',appointment_ref='c1',occurred_at=dt(5,13),
                actor='paciente',action='remarcacao',starts_at=dt(6,14),ends_at=dt(6,15))

    def test_no_show_counted(self):
        self.booking()
        self.s.change(self.a,event_ref='e2',appointment_ref='c1',occurred_at=dt(5,11),
                      actor='clinica',action='falta')
        self.assertEqual(self.s.timeline(self.a,patient_ref='p1')['summary']['faltas_registradas'],1)

    def test_patient_reported_reason_only_clinician_reads(self):
        self.booking()
        self.s.record_context(self.a,entry_ref='mot1',appointment_ref='c1',
            occurred_at=dt(1,10),kind='motivo_informado',content='Dor no joelho',source='paciente')
        self.assertEqual(self.s.timeline(self.a,patient_ref='p1')['clinical_context'],[])
        self.assertEqual(self.s.timeline(self.admin,patient_ref='p1')['clinical_context'],[])
        self.assertEqual(self.s.timeline(self.doc,patient_ref='p1')['clinical_context'][0]['content'],'Dor no joelho')
        with self.assertRaises(PermissionError): self.s.briefing(self.a,appointment_ref='c1')

    def test_patient_informs_exams_vs_clinician_confirms(self):
        self.booking()
        self.s.record_context(self.a,entry_ref='ex1',appointment_ref='c1',
             occurred_at=dt(2,9),kind='exames_previstos',content='Levará ressonância',source='paciente')
        self.s.record_context(self.doc,entry_ref='ex2',appointment_ref='c1',
             occurred_at=dt(5,10),kind='exames_trazidos',content='Exame apresentado',source='profissional')
        ctx=self.s.briefing(self.doc,appointment_ref='c1')['context']
        self.assertEqual(len(ctx),2)
        self.assertEqual([x['source'] for x in ctx],['paciente','profissional'])

    def test_scheduler_cannot_confirm_exams_clinically(self):
        self.booking()
        with self.assertRaises(PermissionError):
            self.s.record_context(self.a,entry_ref='ex2',appointment_ref='c1',
              occurred_at=dt(5,10),kind='exames_trazidos',content='Exame apresentado',source='profissional')

    def test_context_idempotence(self):
        self.booking()
        kw=dict(entry_ref='x1',appointment_ref='c1',occurred_at=dt(2,9),
                kind='motivo_informado',content='Motivo informado')
        self.assertTrue(self.s.record_context(self.a,**kw))
        self.assertFalse(self.s.record_context(self.a,**kw))
        kw['content']='Mudou'
        with self.assertRaises(HistoryConflict): self.s.record_context(self.a,**kw)

    def test_cross_clinic_access_denied(self):
        self.booking()
        self.assertEqual(self.s.timeline(self.b,patient_ref='p1')['appointments'],[])
        with self.assertRaises(LookupError): self.s.briefing(self.b,appointment_ref='c1')

    def test_same_patient_id_other_clinic_isolated(self):
        self.booking()
        self.s.book(self.b,event_ref='b1',appointment_ref='c1',patient_ref='p1',
            professional_ref='fis1',specialty='fisioterapia',visit_kind='avaliacao',
            payment_mode='particular',starts_at=dt(8,8),ends_at=dt(8,9),occurred_at=dt(1,11))
        self.assertEqual(self.s.timeline(self.b,patient_ref='p1')['appointments'][0]['specialty'],'fisioterapia')
        self.assertEqual(self.s.timeline(self.a,patient_ref='p1')['appointments'][0]['specialty'],'medicina')

    def test_naive_times_refused(self):
        with self.assertRaises(ValueError): self.booking(starts_at=datetime(2026,10,5,9))

    def test_malformed_ids_refused(self):
        with self.assertRaises(ValueError): self.booking(patient_ref='../secret')

    def test_persistence_across_restart(self):
        self.booking()
        self.s=PatientHistoryStore(self.path)
        self.assertEqual(len(self.s.timeline(self.a,patient_ref='p1')['appointments']),1)

    def test_timeline_event_order_and_return_link(self):
        self.booking()
        self.booking(event_ref='e3',appointment_ref='c2',visit_kind='retorno',
            starts_at=dt(22,10),ends_at=dt(22,11),occurred_at=dt(12,9),return_of_ref='c1')
        self.s.record_context(self.a,entry_ref='r1',appointment_ref='c2',
            kind='exames_previstos',content='Paciente levará exames',occurred_at=dt(13,9))
        result=self.s.timeline(self.doc,patient_ref='p1')
        self.assertEqual(len(result['appointments']),2)
        self.assertEqual(result['appointments'][1]['return_of_ref'],'c1')
        self.assertEqual(result['clinical_context'][0]['appointment_ref'],'c2')

    def test_no_clinical_content_in_admin_events(self):
        self.booking()
        self.s.record_context(self.a,entry_ref='r1',appointment_ref='c1',
            kind='motivo_informado',content='Informação confidencial',occurred_at=dt(2,9))
        data=str(self.s.timeline(self.admin,patient_ref='p1'))
        self.assertNotIn('confidencial',data)


if __name__=='__main__': unittest.main()
