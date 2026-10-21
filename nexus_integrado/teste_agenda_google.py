"""Testes offline do conferidor read-only. Nenhuma chamada para Google."""
import os
import unittest
from nexus_engine import NexusMotor, ScheduleError
from nexus_conecta import NexusConecta
from nexus_agenda_google import GoogleCalendarSomenteLeitura

NOW = '2026-10-20T09:00:00-03:00'


def event(s='2026-10-22T14:00:00-03:00', e='2026-10-22T15:00:00-03:00', **kw):
    return {'start': {'dateTime': s}, 'end': {'dateTime': e}, **kw}


def slot(s='2026-10-22T14:00:00-03:00', e='2026-10-22T15:00:00-03:00'):
    return dict(provider_id='dra_a', start_at=s, end_at=e)


def google(fetcher):
    return GoogleCalendarSomenteLeitura({'dra_a': 'agenda-teste@example.com'}, fetch_page=fetcher)


class LeituraCalendar(unittest.TestCase):
    def test_evento_ocupado_bloqueia(self):
        gate = google(lambda calendar, args: {'items': [event()]})
        self.assertFalse(gate.slot_allowed(slot()))

    def test_livre_permitido(self):
        gate = google(lambda calendar, args: {'items': []})
        self.assertTrue(gate.slot_allowed(slot()))

    def test_evento_transparente_ignorado(self):
        gate = google(lambda calendar, args: {'items': [event(transparency='transparent')]})
        self.assertTrue(gate.slot_allowed(slot()))

    def test_evento_cancelado_ignorado(self):
        gate = google(lambda calendar, args: {'items': [event(status='cancelled')]})
        self.assertTrue(gate.slot_allowed(slot()))

    def test_evento_em_outro_horario(self):
        gate = google(lambda calendar, args: {'items': [event('2026-10-22T15:00:00-03:00', '2026-10-22T16:00:00-03:00')]})
        self.assertTrue(gate.slot_allowed(slot()))

    def test_dia_inteiro_bloqueia(self):
        gate = google(lambda calendar, args: {'items': [{'start': {'date': '2026-10-22'}, 'end': {'date': '2026-10-23'}}]})
        self.assertFalse(gate.slot_allowed(slot()))

    def test_paginacao(self):
        pages = []
        def read(cal, params):
            pages.append(params.copy())
            if 'pageToken' not in params:
                return {'items': [], 'nextPageToken':'prox'}
            return {'items':[event()]}
        self.assertFalse(google(read).slot_allowed(slot()))
        self.assertEqual(pages[1]['pageToken'], 'prox')
        self.assertEqual(pages[0]['singleEvents'], 'true')
        self.assertEqual(pages[0]['showDeleted'], 'false')

    def test_mapeamento_obrigatorio(self):
        gate = google(lambda cal, q:{'items':[]})
        with self.assertRaises(ScheduleError):
            gate.slot_allowed(dict(provider_id='nao_cadastrado', start_at=slot()['start_at'],end_at=slot()['end_at']))

    def test_resposta_incompleta_bloqueia(self):
        gate = google(lambda cal,q:{'error': 'sem dados'})
        with self.assertRaises(ScheduleError):
            gate.slot_allowed(slot())

    def test_erro_network_bloqueia(self):
        def fail(cal,q):
            raise ScheduleError('Sem resposta')
        with self.assertRaises(ScheduleError):
            google(fail).slot_allowed(slot())

    def test_token_ausente_bloqueia(self):
        gate = GoogleCalendarSomenteLeitura({'dra_a':'cal@x'},token='',fetch_page=None)
        # Os testes nao alteram variaveis de ambiente do usuario.
        if not os.environ.get('NEXUS_GOOGLE_ACCESS_TOKEN'):
            with self.assertRaises(ScheduleError):
                gate.slot_allowed(slot())

    def test_paginacao_circular_bloqueia(self):
        gate = google(lambda cal,q:{'items':[], 'nextPageToken':'sempre'})
        with self.assertRaises(ScheduleError):
            gate.slot_allowed(slot())

    def test_evento_sem_datas_bloqueia(self):
        with self.assertRaises(ScheduleError):
            google(lambda c,q:{'items':[{'status':'confirmed'}]}).slot_allowed(slot())

    def test_autorizacao_so_ler(self):
        gate=google(lambda cal,q:{'items':[]})
        self.assertFalse(hasattr(gate,'insert_event'))
        self.assertFalse(hasattr(gate,'update_event'))


class AceiteComAgendaExterna(unittest.TestCase):
    def setUp(self):
        self.motor=NexusMotor()
        self.motor.register_provider('dra_a',{'consulta':60})
        self.motor.register_patient('ana','Paciente Ficticia',True)
        for ident,datehour in [('vaga_9','2026-10-22T09:00:00-03:00'),('vaga_14','2026-10-22T14:00:00-03:00'),('vaga_15','2026-10-22T15:00:00-03:00'),('antiga','2026-10-29T14:00:00-03:00')]:
            from datetime import timedelta
            from nexus_engine import dt
            start=dt(datehour)
            self.motor.add_slot(ident,'dra_a',start.isoformat(),(start+timedelta(hours=1)).isoformat())
        self.original=self.motor.add_appointment('ana','antiga','consulta')
        self.busy={'vaga_9':True,'vaga_14':False,'vaga_15':False}
        def simulated_google(calendar,query):
            events=[]
            for ident in ('vaga_9','vaga_14','vaga_15'):
                if self.busy[ident]:
                    s=self.motor._slot(ident)
                    events.append(event(s['start_at'],s['end_at']))
            return {'items':events}
        self.menu=NexusConecta(self.motor,slot_guard=google(simulated_google).slot_allowed)

    def tearDown(self):
        self.motor.close()

    def test_menu_exclui_ocupacao_externa(self):
        menu=self.menu.create_early_menu(self.original,NOW)
        self.assertEqual([a['slot_id'] for a in menu['options']], ['vaga_14','vaga_15'])

    def test_ocupacao_nova_bloqueia_aceite_e_preserva_original(self):
        menu=self.menu.create_early_menu(self.original,NOW)
        self.busy['vaga_14']=True
        ans=self.menu.process_message(event_id='evt-1',proposal_id=menu['proposal_id'],patient_id='ana',text='1',now=NOW)
        self.assertEqual(ans['status'],'unavailable_choice')
        self.assertEqual(self.motor.con.execute('SELECT status FROM appointments WHERE id=?',(self.original,)).fetchone()[0],'scheduled')
        self.assertEqual([a['slot_id'] for a in ans['options']], ['vaga_15'])
        ans2=self.menu.process_message(event_id='evt-2',proposal_id=menu['proposal_id'],patient_id='ana',text='2',now=NOW)
        self.assertEqual(ans2['status'],'accepted')
        self.assertEqual(ans2['freed_slot_id'],'antiga')

    def test_falha_no_google_nao_altera_agendamento(self):
        menu=self.menu.create_early_menu(self.original,NOW)
        def failure(slot):
            raise ScheduleError('indisponivel')
        self.menu.slot_guard=failure
        with self.assertRaises(ScheduleError):
            self.menu.process_message(event_id='evt-x',proposal_id=menu['proposal_id'],patient_id='ana',text='1',now=NOW)
        self.assertEqual(self.motor.con.execute('SELECT status FROM appointments WHERE id=?',(self.original,)).fetchone()[0],'scheduled')


if __name__ == '__main__':
    unittest.main()
