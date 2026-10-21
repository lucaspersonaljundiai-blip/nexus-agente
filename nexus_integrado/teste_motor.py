import unittest
from nexus_engine import NexusMotor, ScheduleError

D='2026-10-20T09:00:00-03:00'

class TestMotor(unittest.TestCase):
    def setUp(self):
        self.m=NexusMotor()
        m=self.m
        m.register_provider('p',{'consulta':60,'retorno':30})
        m.register_provider('p2',{'consulta':60})
        for name, early in [('c',False),('a',True),('b',False),('x',False)]:
            m.register_patient(name,name,early)
        m.add_slot('s1','p','2026-10-22T14:00:00-03:00','2026-10-22T15:00:00-03:00')
        m.add_slot('s2','p','2026-10-29T14:00:00-03:00','2026-10-29T15:00:00-03:00')
        m.add_slot('parallel','p2','2026-10-22T14:00:00-03:00','2026-10-22T15:00:00-03:00')
    def tearDown(self): self.m.close()
    def populate(self):
        m=self.m
        c=m.add_appointment('c','s1','consulta')
        m.add_appointment('a','s2','consulta')
        m.add_waitlist('b','consulta', [('2026-10-29T13:00:00-03:00','2026-10-29T16:00:00-03:00')],D)
        return c
    def test_double_booking_fails(self):
        self.m.add_appointment('c','s1','consulta')
        with self.assertRaises(ScheduleError): self.m.add_appointment('b','s1','consulta')
    def test_same_provider_overlap_fails(self):
        with self.assertRaises(ScheduleError):
            self.m.add_slot('bad','p','2026-10-22T14:30:00-03:00','2026-10-22T15:30:00-03:00')
    def test_timezone_required(self):
        with self.assertRaises(ScheduleError):
            self.m.add_slot('bad','p','2026-10-23T14:00:00','2026-10-23T15:00:00')
    def test_patient_overlap_across_providers_fails(self):
        self.m.add_appointment('c','s1','consulta')
        with self.assertRaises(ScheduleError): self.m.add_appointment('c','parallel','consulta')
    def test_procedure_duration_and_provider(self):
        self.m.add_slot('short','p','2026-10-25T14:00:00-03:00','2026-10-25T14:30:00-03:00')
        with self.assertRaises(ScheduleError): self.m.add_appointment('x','short','consulta')
        self.m.add_appointment('x','short','retorno')
        with self.assertRaises(ScheduleError): self.m.add_appointment('b','parallel','retorno')
    def test_cancel_only_scheduled(self):
        c=self.m.add_appointment('c','s1','consulta')
        self.assertEqual(self.m.cancel(c),'s1')
        with self.assertRaises(ScheduleError): self.m.cancel(c)
    def test_future_appointment_has_priority_and_frees_slot(self):
        c=self.populate();self.m.cancel(c)
        o=self.m.offer_next('s1',D)
        self.assertEqual((o['patient_id'],o['kind']),('a','early'))
        result=self.m.answer_offer(o['offer_id'],True,'2026-10-20T09:02:00-03:00')
        self.assertEqual(result['freed_slot_id'],'s2')
        next_offer=self.m.offer_next('s2','2026-10-20T09:03:00-03:00')
        self.assertEqual((next_offer['patient_id'],next_offer['kind']),('b','waitlist'))
    def test_decline_does_not_move(self):
        c=self.populate();self.m.cancel(c)
        o=self.m.offer_next('s1',D)
        self.assertEqual(self.m.answer_offer(o['offer_id'],False,'2026-10-20T09:01:00-03:00')['status'],'declined')
        self.assertTrue(any(a['name']=='a' and a['slot_id']=='s2' and a['status']=='scheduled' for a in self.m.appointments()))
    def test_pending_offer_blocks_simultaneous_offer(self):
        c=self.populate();self.m.cancel(c)
        self.assertIsNotNone(self.m.offer_next('s1',D))
        self.assertIsNone(self.m.offer_next('s1',D))
    def test_expired_offer_cannot_be_accepted(self):
        c=self.populate();self.m.cancel(c)
        o=self.m.offer_next('s1',D,ttl_minutes=1)
        self.assertEqual(self.m.answer_offer(o['offer_id'],True,'2026-10-20T09:01:00-03:00')['status'],'expired')
        self.assertEqual(self.m.report()['offers_pending'],0)
    def test_repeated_accept_cannot_duplicate(self):
        c=self.populate();self.m.cancel(c)
        o=self.m.offer_next('s1',D)
        self.m.answer_offer(o['offer_id'],True,'2026-10-20T09:01:00-03:00')
        with self.assertRaises(ScheduleError): self.m.answer_offer(o['offer_id'],True,'2026-10-20T09:02:00-03:00')
    def test_no_show_not_counted_as_concluded(self):
        c=self.populate();self.m.cancel(c)
        o=self.m.offer_next('s1',D)
        res=self.m.answer_offer(o['offer_id'],True,'2026-10-20T09:01:00-03:00')
        self.m.finish(res['appointment_id'],False)
        self.assertEqual(self.m.report()['concluded_after_early_move'],0)
    def test_completed_waitlist_is_separate_from_moved(self):
        c=self.populate();self.m.cancel(c)
        o=self.m.offer_next('s1',D)
        a=self.m.answer_offer(o['offer_id'],True,'2026-10-20T09:01:00-03:00')
        o=self.m.offer_next('s2','2026-10-20T09:02:00-03:00')
        b=self.m.answer_offer(o['offer_id'],True,'2026-10-20T09:03:00-03:00')
        self.assertEqual(self.m.report()['concluded_from_waitlist'],0)
        self.m.finish(a['appointment_id'],True);self.m.finish(b['appointment_id'],True)
        r=self.m.report()
        self.assertEqual(r['concluded_from_waitlist'],1)
        self.assertEqual(r['concluded_after_early_move'],1)
        self.assertTrue(r['causal_extra_appointments'].startswith('NAO_MEDIDO'))
    def test_unavailable_waitlist_skipped(self):
        self.m.add_waitlist('b','consulta', [('2026-10-22T17:00:00-03:00','2026-10-22T18:00:00-03:00')],D)
        self.assertIsNone(self.m.offer_next('s1',D))
    def test_waitlist_with_busy_patient_skipped(self):
        self.m.add_appointment('b','parallel','consulta')
        self.m.add_waitlist('b','consulta', [('2026-10-22T13:00:00-03:00','2026-10-22T16:00:00-03:00')],D)
        self.assertIsNone(self.m.offer_next('s1',D))

if __name__ == '__main__': unittest.main(verbosity=2)
