import unittest
from datetime import timedelta
from nexus_engine import NexusMotor, ScheduleError, dt
from nexus_operacao import NexusOperacao
NOW='2026-10-20T09:00:00-03:00'

class TestOperacao(unittest.TestCase):
    def setUp(self):
        self.m=NexusMotor()
        m=self.m
        m.register_provider('dra',{'consulta':60,'retorno':30})
        for name,early in [('ana',True),('bia',True),('bruno',False),('carla',False),('carlos',False)]:
            m.register_patient(name,name.title(),early)
        for sid,when in [
            ('vaga','2026-10-22T14:00:00-03:00'),
            ('opcao','2026-10-22T09:00:00-03:00'),
            ('origem','2026-10-29T14:00:00-03:00'),
            ('bia_original','2026-10-30T14:00:00-03:00')]:
            m.add_slot(sid,'dra',when,(dt(when)+timedelta(hours=1)).isoformat())
        self.ana=m.add_appointment('ana','origem','consulta')
        self.bia=m.add_appointment('bia','bia_original','consulta')
        self.cancelled=m.add_appointment('carlos','vaga','consulta')
        m.cancel(self.cancelled)
        self.o=NexusOperacao(m)
        for person in ('ana','bia','bruno','carla'):
            self.o.authorize_demo_contact(person,f'demo:{person}',True,NOW)
    def tearDown(self): self.m.close()
    def wait(self,person,slot,after=NOW):
        when= self.m._slot(slot)
        return self.m.add_waitlist(person,'consulta',[(when['start_at'],when['end_at'])],after)
    def queue_ana(self): return self.o.queue_for_vacancy('vaga',NOW)
    def deliver(self,now=NOW): return self.o.dispatch_demo(now)
    def ana_select(self,number='1',event='evt-ana'):
        return self.o.receive_demo(event,'demo:ana',number,'2026-10-20T09:01:00-03:00')
    def test_queue_one_early_menu(self):
        r=self.queue_ana()
        self.assertEqual(r['status'],'early_queued')
        self.assertEqual(self.o.audit_summary()['queued'],1)
    def test_early_menu_lists_all_slots(self):
        self.queue_ana(); batch=self.deliver()['simulated_messages']
        self.assertEqual(len(batch),1)
        self.assertIn('22/10',batch[0]['message'])
        self.assertIn('09:00',batch[0]['message'])
        self.assertIn('14:00',batch[0]['message'])
    def test_no_actual_sending_is_reported(self):
        self.queue_ana(); messages=self.deliver()['simulated_messages']
        self.assertEqual(messages[0]['status'],'SIMULADO_NAO_ENVIADO')
    def test_no_permission_no_contact(self):
        self.o.authorize_demo_contact('ana','demo:ana',False,NOW)
        self.o.authorize_demo_contact('bia','demo:bia',False,NOW)
        self.assertEqual(self.queue_ana()['status'],'no_candidate')
        self.assertEqual(self.deliver()['simulated_messages'],[])
    def test_refuse_to_use_real_phone_number(self):
        with self.assertRaises(ScheduleError):
            self.o.authorize_demo_contact('ana','+5511999999999',True,NOW)
    def test_duplicate_offer_not_enqueued(self):
        first=self.queue_ana()
        again=self.queue_ana()
        self.assertEqual(again['status'],'already_offered')
        self.assertEqual(first['outbox_id'],again['outbox_id'])
        self.assertEqual(self.o.audit_summary()['queued'],1)
    def test_quiet_hours_hold_queue(self):
        self.queue_ana(); r=self.deliver('2026-10-20T22:00:00-03:00')
        self.assertEqual(r['status'],'quiet_hours')
        self.assertEqual(self.o.audit_summary()['queued'],1)
    def test_delivery_idempotent(self):
        self.queue_ana();self.assertEqual(len(self.deliver()['simulated_messages']),1)
        self.assertEqual(len(self.deliver()['simulated_messages']),0)
    def test_duplicate_reply_idempotent(self):
        self.queue_ana();self.deliver()
        a=self.ana_select();b=self.ana_select()
        self.assertEqual(a,b)
        self.assertEqual(a['status'],'accepted')
    def test_same_event_different_sender_rejected(self):
        self.queue_ana();self.deliver();self.ana_select()
        with self.assertRaises(ScheduleError):
            self.o.receive_demo('evt-ana','demo:bia','1',NOW)
    def test_no_accept_before_message_dispatched(self):
        self.queue_ana()
        self.assertEqual(self.ana_select()['status'],'no_pending')
    def test_ambiguous_response_preserves_appointment(self):
        self.queue_ana();self.deliver()
        self.assertEqual(self.ana_select('me liga')['status'],'invalid')
        self.assertEqual([a['slot_id'] for a in self.m.appointments() if a['patient_id']=='ana' and a['status']=='scheduled'],['origem'])
    def test_optout_blocks_and_preserves_original(self):
        self.queue_ana();self.deliver()
        r=self.o.receive_demo('stop','demo:ana','PARAR',NOW)
        self.assertEqual(r['status'],'opted_out')
        self.assertEqual(self.ana_select(event='later')['status'],'blocked')
        self.assertEqual([a['slot_id'] for a in self.m.appointments() if a['patient_id']=='ana' and a['status']=='scheduled'],['origem'])
    def test_permission_revoked_before_dispatch_suppresses(self):
        self.queue_ana()
        self.o.authorize_demo_contact('ana','demo:ana',False,NOW)
        self.assertEqual(self.deliver()['simulated_messages'],[])
        self.assertEqual(self.o.audit_summary()['suppressed'],1)
    def test_both_vacancies_reoffered_when_picks_other_slot(self):
        self.wait('bruno','origem');self.wait('carla','vaga')
        self.o.authorize_demo_contact('bia','demo:bia',False,NOW)
        self.queue_ana();self.deliver();r=self.ana_select('1')
        self.assertEqual(r['new_slot_id'],'opcao')
        items=self.o.db.execute("SELECT kind,trigger_slot_id,patient_id FROM nexus_outbox WHERE kind='waitlist' ORDER BY id").fetchall()
        self.assertEqual({i['trigger_slot_id']:i['patient_id'] for i in items},{'origem':'bruno','vaga':'carla'})
    def test_cascade_waitlist_confirmation(self):
        self.wait('bruno','origem');self.wait('carla','vaga')
        self.o.authorize_demo_contact('bia','demo:bia',False,NOW)
        self.queue_ana();self.deliver();self.ana_select('1')
        self.assertEqual(len(self.deliver()['simulated_messages']),2)
        for person in ('bruno','carla'):
            r=self.o.receive_demo('evt-'+person,'demo:'+person,'SIM','2026-10-20T09:02:00-03:00')
            self.assertEqual(r['status'],'accepted')
        active={a['patient_id']:a['slot_id'] for a in self.m.appointments() if a['status']=='scheduled'}
        self.assertEqual(active['ana'],'opcao')
        self.assertEqual(active['bruno'],'origem')
        self.assertEqual(active['carla'],'vaga')
    def test_waitlist_no_autobook_before_confirmation(self):
        self.wait('bruno','vaga')
        self.o.authorize_demo_contact('ana','demo:ana',False,NOW)
        self.o.authorize_demo_contact('bia','demo:bia',False,NOW)
        r=self.queue_ana();self.assertEqual(r['status'],'waitlist_queued')
        self.assertTrue(self.m._slot_free('vaga'))
        self.deliver()
        self.assertTrue(self.m._slot_free('vaga'))
    def test_waitlist_refusal_next_patient(self):
        self.wait('bruno','vaga');self.wait('carla','vaga','2026-10-20T09:02:00-03:00')
        for name in ('ana','bia'):self.o.authorize_demo_contact(name,'demo:'+name,False,NOW)
        self.queue_ana();self.deliver()
        r=self.o.receive_demo('evt-bruno','demo:bruno','NAO','2026-10-20T09:01:00-03:00')
        self.assertEqual(r['status'],'declined')
        self.assertEqual(self.o.audit_summary()['queued'],1)
        self.assertEqual(self.deliver()['simulated_messages'][0]['channel_ref'],'demo:carla')
    def test_waitlist_bad_answer_keeps_slot_free(self):
        self.wait('bruno','vaga')
        for name in ('ana','bia'):self.o.authorize_demo_contact(name,'demo:'+name,False,NOW)
        self.queue_ana();self.deliver()
        r=self.o.receive_demo('evt-bruno','demo:bruno','talvez','2026-10-20T09:01:00-03:00')
        self.assertEqual(r['status'],'needs_clarification')
        self.assertTrue(self.m._slot_free('vaga'))
    def test_no_pending_offer_sent_after_slot_booked(self):
        self.queue_ana()
        self.m.add_appointment('carlos','vaga','consulta')
        # ainda há a alternativa de 09h; ela aparece, a vaga de 14h sai do menu
        sent=self.deliver()['simulated_messages']
        self.assertEqual(len(sent),1)
        self.assertNotIn('14:00',sent[0]['message'])
    def test_source_cancelled_before_dispatch_prevents_invite(self):
        self.queue_ana()
        self.m.cancel(self.ana)
        self.assertEqual(self.deliver()['simulated_messages'],[])
    def test_expired_menu_not_sent(self):
        self.queue_ana()
        self.assertEqual(self.deliver('2026-10-20T11:00:00-03:00')['simulated_messages'],[])
    def test_audit_counts(self):
        self.queue_ana();self.deliver();self.ana_select()
        audit=self.o.audit_summary()
        self.assertGreaterEqual(audit['audit_entries'],6)
        self.assertEqual(audit['replies_unique'],1)
    def test_two_patients_race_one_slot(self):
        self.queue_ana();self.deliver()
        self.o.queue_early(self.bia,NOW,trigger_slot_id='vaga')
        # Bia pode ter a vaga em sua propria mensagem
        # Ana confirma primeiro; Bia perde a vaga, mas preserva consulta original.
        self.deliver()
        self.ana_select('2')
        r=self.o.receive_demo('evt-bia','demo:bia','2','2026-10-20T09:02:00-03:00')
        self.assertNotEqual(r['status'],'accepted')
        self.assertEqual([a['slot_id'] for a in self.m.appointments() if a['patient_id']=='bia' and a['status']=='scheduled'],['bia_original'])

if __name__=='__main__':unittest.main(verbosity=2)

class TestReconciliacao(unittest.TestCase):
    def setUp(self):
        self.m=NexusMotor()
        m=self.m
        m.register_provider('p',{'consulta':60})
        for p in ('bruno','carla'):
            m.register_patient(p,p)
        m.add_slot('v','p','2026-10-25T10:00:00-03:00','2026-10-25T11:00:00-03:00')
        for i,p in enumerate(('bruno','carla')):
            m.add_waitlist(p,'consulta',[("2026-10-25T09:00:00-03:00","2026-10-25T12:00:00-03:00")],
                           '2026-10-20T09:0%d:00-03:00'%i)
        self.o=NexusOperacao(m)
        for p in ('bruno','carla'):
            self.o.authorize_demo_contact(p,'demo:'+p,True,NOW)
    def tearDown(self):self.m.close()
    def test_expired_offer_replaced_by_next_waitlist_person(self):
        self.assertEqual(self.o.queue_for_vacancy('v',NOW)['patient_id'],'bruno')
        self.o.dispatch_demo(NOW)
        # A conciliacao encerra oferta expirada e recupera vaga para outra pessoa.
        r=self.o.reconcile('2026-10-20T11:00:00-03:00')
        self.assertEqual(r['expired_invites'],1)
        self.assertEqual(self.o.dispatch_demo('2026-10-20T11:01:00-03:00')['simulated_messages'][0]['channel_ref'],'demo:carla')
    def test_reconcile_twice_does_not_duplicate(self):
        self.o.queue_for_vacancy('v',NOW)
        self.o.reconcile('2026-10-20T11:00:00-03:00')
        n1=self.o.audit_summary()['queued']
        self.o.reconcile('2026-10-20T11:00:00-03:00')
        self.assertEqual(self.o.audit_summary()['queued'],n1)
    def test_queued_expired_is_suppressed(self):
        self.o.queue_for_vacancy('v',NOW)
        self.o.reconcile('2026-10-20T11:00:00-03:00')
        r=self.o.db.execute("SELECT status FROM nexus_outbox WHERE patient_id='bruno'").fetchone()
        self.assertEqual(r['status'],'suppressed')
    def test_persist_after_restart(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as tmp:
            p=str(Path(tmp)/'test.db')
            a=NexusMotor(p)
            a.register_provider('dentista',{'consulta':60})
            a.register_patient('ana','Ana',True)
            for sid,day in [('free','22'),('orig','29')]:
                a.add_slot(sid,'dentista',f'2026-10-{day}T12:00:00-03:00',f'2026-10-{day}T13:00:00-03:00')
            orig=a.add_appointment('ana','orig','consulta')
            oa=NexusOperacao(a)
            oa.authorize_demo_contact('ana','demo:ana',True,NOW)
            queued=oa.queue_early(orig,NOW,trigger_slot_id='free')
            a.close()
            b=NexusMotor(p);ob=NexusOperacao(b)
            self.assertEqual(ob.audit_summary()['queued'],1)
            self.assertEqual(ob.dispatch_demo(NOW)['simulated_messages'][0]['outbox_id'],queued['id'])
            result=ob.receive_demo('persistent-1','demo:ana','1','2026-10-20T09:01:00-03:00')
            self.assertEqual(result['status'],'accepted')
            b.close()
