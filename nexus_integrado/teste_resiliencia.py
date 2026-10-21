"""Testes de recuperacao e atomicidade; somente dados ficticios."""
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from nexus_engine import NexusMotor, ScheduleError, dt
from nexus_operacao import NexusOperacao

NOW = '2026-10-20T09:00:00-03:00'

class Resiliencia(TestCase):
    def setUp(self):
        self.m=NexusMotor()
        self.m.register_provider('p',{'avaliacao':60})
        for who,early in [('ana',True),('bruno',False),('carla',False)]:
            self.m.register_patient(who,who.title(),early)
        self.m.add_slot('livre','p','2026-10-22T10:00:00-03:00','2026-10-22T11:00:00-03:00')
        self.m.add_slot('original','p','2026-10-29T10:00:00-03:00','2026-10-29T11:00:00-03:00')
        self.a=self.m.add_appointment('ana','original','avaliacao')
        self.o=NexusOperacao(self.m)
        for who in ('ana','bruno','carla'):
            self.o.authorize_demo_contact(who,'demo:'+who,True,NOW)
    def tearDown(self): self.m.close()

    def _primeira_oferta(self):
        self.assertEqual(self.o.scan_open_slots(NOW)['new_invites'],1)
        self.assertEqual(len(self.o.dispatch_demo(NOW)['simulated_messages']),1)

    def test_scan_encontra_vaga_que_nao_tinha_cancelamento(self):
        self.assertEqual(self.o.scan_open_slots(NOW)['new_invites'],1)
        self.assertEqual(self.o.audit_summary()['queued'],1)

    def test_scan_repetido_nao_reenvia(self):
        self.o.scan_open_slots(NOW)
        self.assertEqual(self.o.scan_open_slots(NOW)['new_invites'],0)
        self.assertEqual(self.o.audit_summary()['queued'],1)

    def test_opcao_com_toda_agenda(self):
        self.m.add_slot('extra','p','2026-10-23T10:00:00-03:00','2026-10-23T11:00:00-03:00')
        self.o.scan_open_slots(NOW)
        batch=self.o.dispatch_demo(NOW)['simulated_messages']
        self.assertEqual(len(batch),1)
        self.assertIn('22/10',batch[0]['message'])
        self.assertIn('23/10',batch[0]['message'])

    def test_scan_limite_e_validacao(self):
        for value in (0,-1,501,1.5,True):
            with self.assertRaises(ScheduleError):
                self.o.scan_open_slots(NOW,value)
        self.assertEqual(self.o.scan_open_slots(NOW,1)['slots_checked'],1)

    def test_scan_ignora_vagas_passadas(self):
        self.assertEqual(self.o.scan_open_slots('2026-10-30T10:00:00-03:00')['slots_checked'],0)

    def test_tick_nao_envia_ao_whatsapp(self):
        step=self.o.tick_demo(NOW)
        self.assertEqual(step['scan']['new_invites'],1)
        self.assertEqual(len(step['dispatch']['simulated_messages']),1)
        self.assertEqual(step['dispatch']['simulated_messages'][0]['status'],'SIMULADO_NAO_ENVIADO')

    def test_tick_retem_mensagem_22h(self):
        step=self.o.tick_demo('2026-10-20T22:00:00-03:00')
        self.assertEqual(step['dispatch']['status'],'quiet_hours')
        self.assertEqual(self.o.audit_summary()['queued'],1)

    def test_evento_identico_nao_remarca_mais_de_uma_vez(self):
        self._primeira_oferta()
        one=self.o.receive_demo('e1','demo:ana','1','2026-10-20T09:01:00-03:00')
        two=self.o.receive_demo('e1','demo:ana','1','2026-10-20T09:02:00-03:00')
        self.assertEqual(one,two)
        self.assertEqual(self.o.audit_summary()['replies_unique'],1)

    def test_evento_id_igual_com_conteudo_diferente_rejeitado(self):
        self._primeira_oferta()
        self.o.receive_demo('e1','demo:ana','1','2026-10-20T09:01:00-03:00')
        with self.assertRaises(ScheduleError):
            self.o.receive_demo('e1','demo:ana','2','2026-10-20T09:02:00-03:00')

    def test_falha_na_cascata_reverte_aceite_integralmente(self):
        self._primeira_oferta()
        with patch.object(self.o,'queue_for_vacancy',side_effect=RuntimeError('falha simulada')):
            with self.assertRaisesRegex(RuntimeError,'falha simulada'):
                self.o.receive_demo('e1','demo:ana','1','2026-10-20T09:01:00-03:00')
        active=self.m.con.execute("SELECT slot_id FROM appointments WHERE patient_id='ana' AND status='scheduled'").fetchall()
        self.assertEqual([row['slot_id'] for row in active],['original'])
        self.assertEqual(self.o.audit_summary()['replies_unique'],0)
        successful=self.o.receive_demo('e1','demo:ana','1','2026-10-20T09:01:00-03:00')
        self.assertEqual(successful['status'],'accepted')

    def test_persistencia_e_recuperacao_de_lista_apos_reiniciar(self):
        with TemporaryDirectory() as tmp:
            filename=str(Path(tmp)/'agenda.db')
            first=NexusMotor(filename)
            first.register_provider('p',{'avaliacao':60})
            first.register_patient('bruno','Bruno')
            first.add_slot('vaga','p','2026-10-25T10:00:00-03:00','2026-10-25T11:00:00-03:00')
            first.add_waitlist('bruno','avaliacao',[('2026-10-25T09:00:00-03:00','2026-10-25T12:00:00-03:00')],NOW)
            first_ops=NexusOperacao(first)
            first_ops.authorize_demo_contact('bruno','demo:bruno',True,NOW)
            first.close()
            second=NexusMotor(filename)
            after=NexusOperacao(second)
            result=after.tick_demo(NOW)
            self.assertEqual(result['scan']['new_invites'],1)
            self.assertEqual(result['dispatch']['simulated_messages'][0]['channel_ref'],'demo:bruno')
            second.close()

    def test_migracao_inbox_anterior(self):
        # Banco ficticio que tinha formato anterior sem payload_hash.
        self.m.con.execute('DROP TABLE nexus_inbox')
        self.m.con.execute('''CREATE TABLE nexus_inbox(event_id TEXT PRIMARY KEY,
            channel_ref TEXT NOT NULL,result_json TEXT NOT NULL)''')
        updated=NexusOperacao(self.m)
        cols=[row['name'] for row in updated.db.execute('PRAGMA table_info(nexus_inbox)')]
        self.assertIn('payload_hash',cols)

    def test_segunda_execucao_tick_sem_mensagens_duplicadas(self):
        first=self.o.tick_demo(NOW)
        second=self.o.tick_demo(NOW)
        self.assertEqual(len(first['dispatch']['simulated_messages']),1)
        self.assertEqual(len(second['dispatch']['simulated_messages']),0)

if __name__=='__main__':
    from unittest import main
    main(verbosity=2)
