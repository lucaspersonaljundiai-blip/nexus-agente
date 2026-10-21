"""Testes end-to-end do cenário fictício v0.7: sem rede, sem pacientes reais."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nexus_agenda_google import GoogleCalendarSomenteLeitura
from nexus_engine import NexusMotor, ScheduleError
from nexus_monitor_agenda import MonitorAgenda
from nexus_operacao import NexusOperacao
from nexus_integracao_v07 import NexusIntegracaoV07

NOW='2026-10-20T09:00:00-03:00'
CHANGE='2026-10-20T09:05:00-03:00'
APPROVE='2026-10-20T09:10:00-03:00'
BEGIN='2026-10-20T00:00:00-03:00'
END='2026-11-15T23:59:59-03:00'
CAL='demo:agenda-dentista'


def event(event_id, start, end, status='confirmed'):
    return {'id':event_id,'status':status,'start':{'dateTime':start},'end':{'dateTime':end}}


class BaseV07(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        base=Path(self.tmp.name)
        self.motor=NexusMotor(base/'agenda.sqlite')
        self.motor.register_provider('dentista',{'avaliacao':60})
        self.motor.register_patient('carlos','Carlos — fictício')
        self.motor.register_patient('ana','Ana — fictícia',accepts_early=True)
        self.motor.register_patient('bruno','Bruno — fictício')
        self.motor.register_patient('dani','Dani — fictícia')
        self.motor.add_slot('v22_09','dentista','2026-10-22T09:00:00-03:00','2026-10-22T10:00:00-03:00')
        self.motor.add_slot('v22_14','dentista','2026-10-22T14:00:00-03:00','2026-10-22T15:00:00-03:00')
        self.motor.add_slot('v23_10','dentista','2026-10-23T10:00:00-03:00','2026-10-23T11:00:00-03:00')
        self.motor.add_slot('v29_14','dentista','2026-10-29T14:00:00-03:00','2026-10-29T15:00:00-03:00')
        self.carlos=self.motor.add_appointment('carlos','v22_14','avaliacao')
        self.ana=self.motor.add_appointment('ana','v29_14','avaliacao')
        self.source={
            'demo:carlos':event('demo:carlos','2026-10-22T14:00:00-03:00','2026-10-22T15:00:00-03:00'),
            'demo:ana':event('demo:ana','2026-10-29T14:00:00-03:00','2026-10-29T15:00:00-03:00'),
        }
        self.fail_fetch=False
        def fetch(cal, query):
            if self.fail_fetch:
                raise ScheduleError('Falha externa simulada')
            if cal!=CAL:
                raise AssertionError('Agenda não mapeada')
            from nexus_engine import dt
            items=[]
            for record in self.source.values():
                if record['status']=='cancelled':
                    if query.get('showDeleted')=='true':
                        # Tombstone sem dados clínicos e sem horários
                        items.append({'id':record['id'],'status':'cancelled'})
                    continue
                st=dt(record['start']['dateTime']); en=dt(record['end']['dateTime'])
                if dt(query['timeMin'])<en and st<dt(query['timeMax']):
                    items.append(dict(record))
            return {'items':items}
        self.google=GoogleCalendarSomenteLeitura({'dentista':CAL},fetch_page=fetch,token='DEMO')
        self.monitor=MonitorAgenda(self.google,base/'monitor.sqlite')
        self.operacao=NexusOperacao(self.motor,slot_guard=self.google.slot_allowed)
        for pid in ('ana','bruno','dani'):
            self.operacao.authorize_demo_contact(pid,'demo:'+pid,True,NOW)
        self.motor.add_waitlist('bruno','avaliacao',[(BEGIN,END)],NOW)
        self.motor.add_waitlist('dani','avaliacao',[(BEGIN,END)],NOW)
        self.integracao=NexusIntegracaoV07(self.motor,self.monitor,self.operacao)
        self.integracao.poll_and_review(now=NOW,window_start=BEGIN,window_end=END)

    def tearDown(self):
        self.monitor.close()
        self.motor.close()
        self.tmp.cleanup()

    def cancel_and_detect(self):
        self.integracao.link_demo_event(calendar_id=CAL,event_id='demo:carlos',appointment_id=self.carlos)
        self.source['demo:carlos']={'id':'demo:carlos','status':'cancelled'}
        response=self.integracao.poll_and_review(now=CHANGE,window_start=BEGIN,window_end=END)
        self.assertEqual(response['monitor']['alteracoes_detectadas'],1)
        return response['revisao'][0]['alert_id']

    def status(self, id):
        return self.motor.con.execute('SELECT status FROM appointments WHERE id=?',(id,)).fetchone()['status']


class TestEndToEndV07(BaseV07):
    def test_01_baseline_sem_efeito(self):
        self.assertEqual(self.monitor.pending_alerts(),[])
        self.assertEqual(self.status(self.carlos),'scheduled')
        self.assertEqual(self.motor.con.execute('SELECT count(*) FROM nexus_outbox').fetchone()[0],0)

    def test_02_cancelamento_detectado_sem_mudanca(self):
        aid=self.cancel_and_detect()
        self.assertEqual(self.status(self.carlos),'scheduled')
        self.assertEqual(len(self.integracao.review_queue()),1)
        self.assertEqual(self.integracao.review_queue()[0]['appointment_id'],self.carlos)
        self.assertEqual(self.motor.con.execute('SELECT count(*) FROM nexus_outbox').fetchone()[0],0)

    def test_03_aprovacao_gera_um_menu_todas_opcoes(self):
        aid=self.cancel_and_detect()
        answer=self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(answer['status'],'approved_demo')
        self.assertEqual(answer['queue']['status'],'early_queued')
        self.assertEqual(self.status(self.carlos),'canceled')
        messages=self.operacao.dispatch_demo('2026-10-20T09:11:00-03:00')['simulated_messages']
        self.assertEqual(len(messages),1)
        text=messages[0]['message']
        self.assertIn('22/10',text)
        self.assertIn('23/10',text)
        self.assertEqual(answer['real_messages_sent'],0)
        self.assertEqual(answer['external_events_written'],0)

    def test_04_antecipacao_libera_nova_vaga(self):
        aid=self.cancel_and_detect()
        self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.operacao.dispatch_demo('2026-10-20T09:11:00-03:00')
        r=self.operacao.receive_demo('r1','demo:ana','1','2026-10-20T09:12:00-03:00')
        self.assertEqual(r['status'],'accepted')
        # Uma das alternativas foi ocupada, e a vaga original de Ana
        # voltou para a fila sem contar Ana como consulta adicional.
        self.assertEqual(self.status(self.ana),'moved')
        self.assertFalse(self.motor._slot_free(r['new_slot_id']))
        self.assertTrue(self.motor._slot_free('v29_14'))
        queued=self.motor.con.execute('SELECT count(*) FROM nexus_outbox').fetchone()[0]
        self.assertGreaterEqual(queued,2)

    def test_05_reprocessar_mesmo_alerta_nao_duplica(self):
        aid=self.cancel_and_detect()
        a=self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        before=self.motor.con.execute('SELECT count(*) FROM nexus_outbox').fetchone()[0]
        b=self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        after=self.motor.con.execute('SELECT count(*) FROM nexus_outbox').fetchone()[0]
        self.assertEqual(a['status'],'approved_demo')
        self.assertEqual(b['status'],'already_processed')
        self.assertEqual(before,after)

    def test_06_sem_aprovacao_erro_e_nenhuma_mudanca(self):
        aid=self.cancel_and_detect()
        with self.assertRaises(ScheduleError):
            self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo')
        self.assertEqual(self.status(self.carlos),'scheduled')

    def test_07_autorizacao_do_proprio_bot_negada(self):
        aid=self.cancel_and_detect()
        with self.assertRaises(ScheduleError):
            self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='NEXUS',explicit_confirmation=True)
        self.assertEqual(self.status(self.carlos),'scheduled')

    def test_08_ligacao_evento_nao_existe_baseline(self):
        with self.assertRaises(ScheduleError):
            self.integracao.link_demo_event(calendar_id=CAL,event_id='demo:naoexiste',appointment_id=self.carlos)

    def test_09_ligacao_so_demo(self):
        with self.assertRaises(ScheduleError):
            self.integracao.link_demo_event(calendar_id=CAL,event_id='paciente@email.com',appointment_id=self.carlos)

    def test_10_ligacao_agenda_errada(self):
        with self.assertRaises(ScheduleError):
            self.integracao.link_demo_event(calendar_id='demo:outra',event_id='demo:carlos',appointment_id=self.carlos)

    def test_11_ligacao_agendamento_errado(self):
        with self.assertRaises(ScheduleError):
            self.integracao.link_demo_event(calendar_id=CAL,event_id='demo:carlos',appointment_id=self.ana)

    def test_12_alerta_nao_vinculado_nao_aciona(self):
        self.source['demo:carlos']={'id':'demo:carlos','status':'cancelled'}
        response=self.integracao.poll_and_review(now=CHANGE,window_start=BEGIN,window_end=END)
        aid=response['revisao'][0]['alert_id']
        with self.assertRaises(ScheduleError):
            self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(self.status(self.carlos),'scheduled')

    def test_13_evento_transparente_nao_e_cancelamento(self):
        self.integracao.link_demo_event(calendar_id=CAL,event_id='demo:carlos',appointment_id=self.carlos)
        self.source['demo:carlos']['transparency']='transparent'
        resp=self.integracao.poll_and_review(now=CHANGE,window_start=BEGIN,window_end=END)
        aid=resp['revisao'][0]['alert_id']
        with self.assertRaises(ScheduleError):
            self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(self.status(self.carlos),'scheduled')

    def test_14_evento_sumiu_nao_significa_cancelar(self):
        self.integracao.link_demo_event(calendar_id=CAL,event_id='demo:carlos',appointment_id=self.carlos)
        del self.source['demo:carlos']
        resp=self.integracao.poll_and_review(now=CHANGE,window_start=BEGIN,window_end=END)
        aid=resp['revisao'][0]['alert_id']
        with self.assertRaises(ScheduleError):
            self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(self.status(self.carlos),'scheduled')

    def test_15_horario_ocupado_por_outro_evento(self):
        aid=self.cancel_and_detect()
        self.source['demo:novo']=event('demo:novo','2026-10-22T14:00:00-03:00','2026-10-22T15:00:00-03:00')
        with self.assertRaises(ScheduleError):
            self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(self.status(self.carlos),'scheduled')

    def test_16_conflito_externo_aparece_na_segunda_checada(self):
        aid=self.cancel_and_detect()
        guard=self.operacao.slot_guard
        calls=[0]
        def conflicting_second(slot):
            calls[0]+=1
            if calls[0]==2: return False
            return guard(slot)
        self.operacao.slot_guard=conflicting_second
        with self.assertRaises(ScheduleError):
            self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(self.status(self.carlos),'scheduled')

    def test_17_falha_ao_encaminhar_reverte_cancelamento(self):
        aid=self.cancel_and_detect()
        with patch.object(self.operacao,'queue_for_vacancy',side_effect=RuntimeError('falha simulada')):
            with self.assertRaises(RuntimeError):
                self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(self.status(self.carlos),'scheduled')
        self.assertEqual(self.motor.con.execute('SELECT count(*) FROM nexus_alert_actions').fetchone()[0],0)

    def test_18_se_cancelamento_foi_desfeito_no_google_bloqueia(self):
        aid=self.cancel_and_detect()
        self.source['demo:carlos']=event('demo:carlos','2026-10-22T14:00:00-03:00','2026-10-22T15:00:00-03:00')
        self.integracao.poll_and_review(now='2026-10-20T09:07:00-03:00',window_start=BEGIN,window_end=END)
        with self.assertRaises(ScheduleError):
            self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(self.status(self.carlos),'scheduled')

    def test_19_alteracao_interna_do_agendamento_bloqueia(self):
        aid=self.cancel_and_detect()
        self.motor.cancel(self.carlos)
        with self.assertRaises(ScheduleError):
            self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)

    def test_20_alerta_rejeitado_bloqueia_aprovacao(self):
        aid=self.cancel_and_detect()
        self.assertTrue(self.integracao.reject_alert(aid))
        with self.assertRaises(ScheduleError):
            self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(self.status(self.carlos),'scheduled')

    def test_21_revarredura_mesmo_estado_nao_duplica_alertas(self):
        aid=self.cancel_and_detect()
        another=self.integracao.poll_and_review(now='2026-10-20T09:08:00-03:00',window_start=BEGIN,window_end=END)
        self.assertEqual(another['monitor']['alteracoes_detectadas'],0)
        self.assertEqual(len(another['revisao']),1)

    def test_22_falha_da_fonte_nao_gera_alerta(self):
        self.fail_fetch=True
        with self.assertRaises(ScheduleError):
            self.integracao.poll_and_review(now=CHANGE,window_start=BEGIN,window_end=END)
        self.assertEqual(self.monitor.pending_alerts(),[])

    def test_23_revisao_retentativa_apos_erro_de_gravacao(self):
        aid=self.cancel_and_detect()
        with patch.object(self.monitor,'set_review_status',side_effect=OSError('Erro de IO')):
            with self.assertRaises(OSError):
                self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(self.status(self.carlos),'canceled')
        # A ação local foi concluída em transação própria e não repetirá a remarcação.
        again=self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(again['status'],'already_processed')
        self.assertEqual(self.monitor.pending_alerts(),[])

    def test_24_contato_nao_autorizado_nao_recebe_nenhum_menu(self):
        aid=self.cancel_and_detect()
        self.operacao.authorize_demo_contact('ana','demo:ana',False,CHANGE)
        answer=self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertNotEqual(answer['queue']['status'],'early_queued')
        self.assertEqual(self.motor.con.execute("SELECT count(*) FROM nexus_outbox WHERE patient_id='ana'").fetchone()[0],0)

    def test_25_persistencia_reabre_motor(self):
        aid=self.cancel_and_detect()
        self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        # Em uma conexão separada, é possível ler o evento e a fila já confirmados.
        from sqlite3 import connect
        db=connect(str(Path(self.tmp.name)/'agenda.sqlite'))
        self.assertEqual(db.execute("SELECT status FROM appointments WHERE id=?",(self.carlos,)).fetchone()[0],'canceled')
        self.assertEqual(db.execute('SELECT count(*) FROM nexus_alert_actions').fetchone()[0],1)
        db.close()

    def test_26_cancelamento_com_paciente_sem_aceitar_antecipacao_vai_para_espera(self):
        aid=self.cancel_and_detect()
        self.motor.con.execute("UPDATE patients SET accepts_early=0 WHERE id='ana'")
        answer=self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(answer['queue']['status'],'waitlist_queued')

    def test_27_id_do_evento_nao_fica_salvo_em_texto(self):
        self.integracao.link_demo_event(calendar_id=CAL,event_id='demo:carlos',appointment_id=self.carlos)
        row=self.motor.con.execute('SELECT event_key FROM nexus_calendar_links').fetchone()
        self.assertEqual(len(row['event_key']),64)
        self.assertNotIn('carlos',row['event_key'])

    def test_28_nao_aceita_evento_ja_cancelado_para_link(self):
        self.source['demo:carlos']={'id':'demo:carlos','status':'cancelled'}
        self.integracao.poll_and_review(now=CHANGE,window_start=BEGIN,window_end=END)
        with self.assertRaises(ScheduleError):
            self.integracao.link_demo_event(calendar_id=CAL,event_id='demo:carlos',appointment_id=self.carlos)

    def test_29_nao_aceita_pessoa_de_outro_profissional(self):
        self.motor.register_provider('outro',{'avaliacao':60})
        self.motor.add_slot('v_outro','outro','2026-10-24T14:00:00-03:00','2026-10-24T15:00:00-03:00')
        paciente=self.motor.add_appointment('dani','v_outro','avaliacao')
        with self.assertRaises(ScheduleError):
            self.integracao.link_demo_event(calendar_id=CAL,event_id='demo:carlos',appointment_id=paciente)

    def test_31_vaga_antiga_bloqueada_externamente_nao_e_oferecida(self):
        aid=self.cancel_and_detect()
        self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.operacao.dispatch_demo('2026-10-20T09:11:00-03:00')
        resp=self.operacao.receive_demo('r31','demo:ana','1','2026-10-20T09:12:00-03:00')
        self.assertEqual(resp['status'],'accepted')
        # Sem escrita externa, a consulta original ainda ocupa o Google.
        self.assertFalse(self.google.slot_allowed(self.motor._slot('v29_14')))
        self.assertEqual(self.motor.con.execute(
            "SELECT count(*) FROM nexus_outbox WHERE trigger_slot_id='v29_14'").fetchone()[0],0)

    def test_32_apenas_apos_atualizacao_externa_faz_novo_convite(self):
        aid=self.cancel_and_detect()
        self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.operacao.dispatch_demo('2026-10-20T09:11:00-03:00')
        self.operacao.receive_demo('r32','demo:ana','1','2026-10-20T09:12:00-03:00')
        before=self.operacao.queue_for_vacancy('v29_14','2026-10-20T09:13:00-03:00')
        self.assertEqual(before['status'],'not_free')
        # Simula a recepção atualizando o evento externamente — NÃO é uma
        # gravação do nosso protótipo no Google Calendar.
        self.source['demo:ana']=event('demo:ana','2026-10-22T09:00:00-03:00','2026-10-22T10:00:00-03:00')
        after=self.operacao.queue_for_vacancy('v29_14','2026-10-20T09:14:00-03:00')
        self.assertEqual(after['status'],'waitlist_queued')
        self.assertEqual(after['patient_id'],'dani')

    def test_30_reenvio_nao_cria_segundo_convite(self):
        aid=self.cancel_and_detect()
        self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        count=self.motor.con.execute('SELECT count(*) FROM nexus_outbox').fetchone()[0]
        self.integracao.approve_cancel_demo(aid,APPROVE,approved_by='recepcao_demo',explicit_confirmation=True)
        self.assertEqual(count,self.motor.con.execute('SELECT count(*) FROM nexus_outbox').fetchone()[0])

if __name__=='__main__':
    unittest.main()
