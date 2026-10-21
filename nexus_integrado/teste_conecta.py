import unittest
from datetime import timedelta
from nexus_engine import NexusMotor, ScheduleError, dt
from nexus_conecta import NexusConecta

NOW='2026-10-20T09:00:00-03:00'

class TestConecta(unittest.TestCase):
    def setUp(self):
        self.m=NexusMotor(); m=self.m
        m.register_provider('dra',{'consulta':60,'retorno':30})
        m.register_provider('drb',{'outro':60})
        for p,early in [('ana',True),('bia',True),('carlos',False)]:
            m.register_patient(p,p,early)
        self.add('a1','dra','2026-10-22T09:00:00-03:00',60)
        self.add('a2','dra','2026-10-22T14:00:00-03:00',60)
        self.add('a3','dra','2026-10-23T10:00:00-03:00',60)
        self.add('short','dra','2026-10-24T09:00:00-03:00',30)
        self.add('wrong','drb','2026-10-24T10:00:00-03:00',60)
        self.add('original','dra','2026-10-29T14:00:00-03:00',60)
        self.id=m.add_appointment('ana','original','consulta')
        self.c=NexusConecta(m)
    def tearDown(self): self.m.close()
    def add(self,id,prov,start,minutes):
        self.m.add_slot(id,prov,start,(dt(start)+timedelta(minutes=minutes)).isoformat())
    def new(self,now=NOW,**kwargs):
        return self.c.create_early_menu(self.id,now,**kwargs)
    def reply(self,proposal,text,ident='evt-1',person='ana',now=NOW):
        return self.c.process_message(event_id=ident,proposal_id=proposal['proposal_id'],
                                      patient_id=person,text=text,now=now)
    def active(self):
        return [a for a in self.m.appointments() if a['status']=='scheduled' and a['patient_id']=='ana']
    def test_all_available_choices_in_one_message(self):
        proposal=self.new()
        self.assertEqual([x['slot_id'] for x in proposal['options']],['a1','a2','a3'])
        self.assertEqual(proposal['message'].count('profissional dra'),3)
    def test_invalid_procedure_and_too_short_hidden(self):
        proposal=self.new()
        self.assertNotIn('short',[x['slot_id'] for x in proposal['options']])
        self.assertNotIn('wrong',[x['slot_id'] for x in proposal['options']])
    def test_existing_slot_bookings_are_excluded(self):
        self.m.add_appointment('carlos','a2','consulta')
        self.assertEqual([x['slot_id'] for x in self.new()['options']],['a1','a3'])
    def test_single_proposal_reused_not_replaced(self):
        p=self.new()
        again=self.new()
        self.assertEqual(again['proposal_id'],p['proposal_id'])
        self.assertEqual(self.m.con.execute("SELECT count(*) FROM choice_proposals").fetchone()[0],1)
    def test_chosen_slot_only_moves_orig(self):
        proposal=self.new()
        result=self.reply(proposal,'2')
        self.assertEqual(result['status'],'accepted')
        self.assertEqual(result['new_slot_id'],'a2')
        self.assertEqual(result['freed_slot_id'],'original')
        self.assertEqual([x['slot_id'] for x in self.active()],['a2'])
        self.assertTrue(self.m._slot_free('original'))
    def test_duplicate_event_does_not_double_book(self):
        p=self.new()
        one=self.reply(p,'1')
        two=self.reply(p,'1')
        self.assertEqual(one,two)
        self.assertEqual(len(self.active()),1)
        self.assertEqual(one['status'],'accepted')
    def test_cancel_does_not_move(self):
        p=self.new(); r=self.reply(p,'NÃO')
        self.assertEqual(r['status'],'declined')
        self.assertEqual(self.active()[0]['slot_id'],'original')
    def test_invalid_reply_does_not_book(self):
        p=self.new();r=self.reply(p,'amanhã')
        self.assertEqual(r['status'],'invalid')
        self.assertEqual(self.active()[0]['slot_id'],'original')
    def test_expiration_does_not_book(self):
        p=self.new(ttl_minutes=1)
        r=self.reply(p,'1',now='2026-10-20T09:01:00-03:00')
        self.assertEqual(r['status'],'expired')
        self.assertEqual(self.active()[0]['slot_id'],'original')
    def test_wrong_patient_denied(self):
        p=self.new()
        with self.assertRaises(ScheduleError): self.reply(p,'1',person='bia')
    def test_taken_slot_rechecks_and_preserves_other_options(self):
        p=self.new()
        self.m.add_appointment('carlos','a1','consulta')
        result=self.reply(p,'1')
        self.assertEqual(result['status'],'unavailable_choice')
        self.assertEqual([o['option_number'] for o in result['options']],[2,3])
        self.assertEqual(self.active()[0]['slot_id'],'original')
        r=self.reply(p,'2',ident='evt-2')
        self.assertEqual(r['status'],'accepted')
    def test_new_vacancy_appends_option_number_instead_of_renumber(self):
        p=self.new()
        self.add('new','dra','2026-10-25T10:00:00-03:00',60)
        updated=self.c.current_menu(p['proposal_id'],NOW)
        self.assertEqual(updated['options'][-1]['slot_id'],'new')
        self.assertEqual(updated['options'][-1]['option_number'],4)
    def test_overlapping_patient_bookings_skipped(self):
        self.add('parallel','drb','2026-10-22T09:00:00-03:00',60)
        # 'outro' is the only procedure on other dentist; can't book consulta
        self.m.add_appointment('ana','parallel','outro')
        self.assertEqual([o['slot_id'] for o in self.new()['options']],['a2','a3'])
    def test_unconsenting_patient(self):
        self.add('carlos_future','dra','2026-11-01T14:00:00-03:00',60)
        a=self.m.add_appointment('carlos','carlos_future','consulta')
        with self.assertRaises(ScheduleError):
            self.c.create_early_menu(a,NOW)
    def test_can_trigger_cascade(self):
        self.m.add_waitlist('carlos','consulta',[('2026-10-29T13:00:00-03:00','2026-10-29T16:00:00-03:00')],NOW)
        p=self.new();r=self.reply(p,'3')
        next_o=self.m.offer_next(r['freed_slot_id'],'2026-10-20T09:05:00-03:00')
        self.assertEqual(next_o['patient_id'],'carlos')
        self.assertEqual(self.m.answer_offer(next_o['offer_id'],True,'2026-10-20T09:06:00-03:00')['status'],'accepted')
    def test_same_event_other_patient_rejected(self):
        p=self.new();self.reply(p,'1')
        with self.assertRaises(ScheduleError): self.reply(p,'1',person='bia')
    def test_patient_not_spammed_after_decline(self):
        p=self.new();self.reply(p,'não')
        p2=self.new()
        self.assertIsNone(p2)
    def test_saved_patient_windows_still_apply_on_refresh(self):
        windows=[('2026-10-22T13:00:00-03:00','2026-10-22T16:00:00-03:00')]
        p=self.new(windows=windows)
        self.assertEqual([x['slot_id'] for x in p['options']],['a2'])
        self.add('new_slot','dra','2026-10-23T13:00:00-03:00',60)
        refreshed=self.c.current_menu(p['proposal_id'],NOW)
        self.assertEqual([x['slot_id'] for x in refreshed['options']],['a2'])

    def test_two_patients_compete_for_slot_first_confirmation_wins(self):
        self.add('bia_original','dra','2026-10-30T14:00:00-03:00',60)
        b_id=self.m.add_appointment('bia','bia_original','consulta')
        a=self.new()
        b=self.c.create_early_menu(b_id,NOW)
        ar=self.reply(a,'1',ident='for-ana')
        self.assertEqual(ar['status'],'accepted')
        br=self.c.process_message(event_id='for-bia',proposal_id=b['proposal_id'],
                                  patient_id='bia',text='1',now=NOW)
        self.assertEqual(br['status'],'unavailable_choice')
        self.assertEqual([x['slot_id'] for x in self.m.appointments()
                         if x['patient_id']=='bia' and x['status']=='scheduled'],['bia_original'])

    def test_expired_offer_cooldown(self):
        p=self.new(ttl_minutes=1)
        self.c.current_menu(p['proposal_id'],'2026-10-20T09:01:00-03:00')
        self.assertIsNone(self.new(now='2026-10-20T10:00:00-03:00'))
        newer=self.new(now='2026-10-21T09:02:00-03:00')
        self.assertNotEqual(newer['proposal_id'],p['proposal_id'])

    def test_nonexisting_choice_does_not_book(self):
        p=self.new();r=self.reply(p,'99')
        self.assertEqual(r['status'],'invalid')
    def test_none_when_all_choices_occupied(self):
        for slot in ['a1','a2','a3']:
            self.m.add_appointment('carlos',slot,'consulta')
        self.assertIsNone(self.new())
    def test_stale_reply_after_expire(self):
        p=self.new(ttl_minutes=1)
        self.c.current_menu(p['proposal_id'],'2026-10-20T09:02:00-03:00')
        self.assertEqual(self.reply(p,'1',now='2026-10-20T09:02:00-03:00')['status'],'expired')

if __name__=='__main__': unittest.main(verbosity=2)
