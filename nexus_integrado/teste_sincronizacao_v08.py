"""Testes v0.8: sincronizacao ficticia e recuperacao de falhas."""
import tempfile
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from nexus_engine import NexusMotor, ScheduleError, dt
from nexus_conecta import NexusConecta
from nexus_sincronizacao_v08 import (
    AgendaExternaFicticia, CalendarConflict, CalendarUncertain,
    GoogleEventsWriteAdapter, NexusSyncV08)

NOW='2026-10-20T09:00:00-03:00'
START='2026-10-22T09:00:00-03:00'
END='2026-10-22T10:00:00-03:00'
OTHER='2026-10-22T14:00:00-03:00'
OTHER_END='2026-10-22T15:00:00-03:00'
ORIG='2026-10-29T14:00:00-03:00'
ORIG_END='2026-10-29T15:00:00-03:00'
CAL='demo:agenda'
EVENT='demo:ana'

class BaseV08(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.file=Path(self.tmp.name)/'nexus.sqlite'
        self.m=NexusMotor(self.file)
        self.m.register_provider('dentista', {'consulta':60})
        self.m.register_patient('ana','Ana ficticia',True)
        self.m.register_patient('bruno','Bruno ficticio')
        self.m.add_slot('v1','dentista',START,END)
        self.m.add_slot('v2','dentista',OTHER,OTHER_END)
        self.m.add_slot('orig','dentista',ORIG,ORIG_END)
        self.src=self.m.add_appointment('ana','orig','consulta')
        self.g=AgendaExternaFicticia()
        self.g.add(CAL,EVENT,ORIG,ORIG_END)
        self.menu=NexusConecta(self.m,slot_guard=lambda slot:
            not self.g.occupied(CAL,slot['start_at'],slot['end_at'],ignore_event_id=EVENT))
        self.p=self.menu.create_early_menu(self.src,NOW)
        self.s=NexusSyncV08(self.m,self.menu,self.g,{'dentista':CAL})

    def tearDown(self):
        self.m.close()
        self.tmp.cleanup()

    def accept(self, request='demo:r1', number=1, **kwargs):
        params={'request_id':request, 'proposal_id':self.p['proposal_id'],
                'patient_id':'ana','option_number':number,'calendar_id':CAL,
                'event_id':EVENT,'now':NOW}
        params.update(kwargs)
        return self.s.accept_choice_demo(**params)

    def state(self):
        return self.m.con.execute("SELECT status FROM appointments WHERE id=?",(self.src,)).fetchone()[0]

    def count(self):
        return self.m.con.execute("SELECT count(*) FROM appointments WHERE status='scheduled'").fetchone()[0]

    def event_place(self):
        e=self.g.get(CAL, EVENT)
        return e['start']['dateTime'], e['end']['dateTime']

class TestSyncV08(BaseV08):
    def test_01_three_options_one_message(self):
        self.assertEqual(len(self.p['options']),2)
        self.assertIn('1.',self.p['message'])
        self.assertIn('2.',self.p['message'])

    def test_02_confirm_external_and_local(self):
        r=self.accept()
        self.assertEqual(r['status'],'completed')
        self.assertEqual(r['messages_sent'],0)
        self.assertEqual(self.event_place(),(START,END))
        self.assertEqual(self.state(),'moved')
        self.assertEqual(self.count(),1)
        self.assertEqual(self.g.put_count,1)
        self.assertTrue(self.m._slot_free('orig'))

    def test_03_original_event_identity_preserved(self):
        self.accept()
        self.assertEqual(list(self.g.events),[(CAL,EVENT)])
        self.assertEqual(self.g.get(CAL, EVENT)['id'],EVENT)

    def test_04_duplicate_message_is_idempotent(self):
        a=self.accept()
        b=self.accept()
        self.assertEqual(a,b)
        self.assertEqual(self.g.put_count,1)
        self.assertEqual(self.count(),1)

    def test_05_same_request_different_choice_rejected(self):
        self.accept()
        with self.assertRaises(ScheduleError):self.accept(number=2)

    def test_06_occupied_target_prevents_preparation(self):
        self.g.add(CAL,'demo:block',START,END)
        with self.assertRaises(CalendarConflict):self.accept()
        self.assertEqual(self.state(),'scheduled')
        self.assertEqual(self.g.put_count,0)

    def test_07_external_etag_conflict_when_replaying_prepared(self):
        original=self.s.reconcile_demo
        with patch.object(self.s, 'reconcile_demo',return_value={'status':'prepared'}):
            self.accept()
        self.g.events[(CAL,EVENT)]['etag']='"v2"'
        self.assertEqual(original('demo:r1')['status'],'conflict')
        self.assertEqual(self.event_place(),(ORIG,ORIG_END))
        self.assertEqual(self.state(),'scheduled')

    def test_08_new_booking_after_preparation(self):
        with patch.object(self.s, 'reconcile_demo',return_value={'status':'prepared'}):
            self.accept()
        self.g.add(CAL,'demo:block',START,END)
        self.assertEqual(self.s.reconcile_demo('demo:r1')['status'],'conflict')
        self.assertEqual(self.state(),'scheduled')

    def test_09_timeout_after_server_write_resumes_without_double_put(self):
        self.g.timeout_after_put=True
        a=self.accept()
        self.assertEqual(a['status'],'uncertain')
        self.assertEqual(self.event_place(),(START,END))
        b=self.s.reconcile_demo('demo:r1')
        self.assertEqual(b['status'],'completed')
        self.assertEqual(self.g.put_count,1)

    def test_10_failure_before_put_retries_safely(self):
        self.g.fail_before_put=True
        self.assertEqual(self.accept()['status'],'uncertain')
        self.assertEqual(self.state(),'scheduled')
        self.g.fail_before_put=False
        self.assertEqual(self.s.reconcile_demo('demo:r1')['status'],'completed')
        self.assertEqual(self.g.put_count,1)

    def test_11_crash_after_put_before_local_can_resume(self):
        def crash():raise SystemExit('queda ficticia')
        self.s.after_put_hook=crash
        with self.assertRaises(SystemExit):self.accept()
        self.assertEqual(self.state(),'scheduled')
        self.assertEqual(self.event_place(),(START,END))
        self.s=NexusSyncV08(self.m,self.menu,self.g,{'dentista':CAL})
        self.assertEqual(self.s.reconcile_demo('demo:r1')['status'],'completed')
        self.assertEqual(self.g.put_count,1)

    def test_12_local_conflict_compensates_external(self):
        def compete():self.m.add_appointment('bruno','v1','consulta')
        self.s.after_put_hook=compete
        r=self.accept()
        self.assertEqual(r['status'],'compensated')
        self.assertEqual(self.event_place(),(ORIG,ORIG_END))
        self.assertEqual(self.state(),'scheduled')
        self.assertEqual(self.g.put_count,2)

    def test_13_external_conflict_postwrite_compensates(self):
        def compete():self.g.add(CAL,'demo:block',START,END)
        self.s.after_put_hook=compete
        r=self.accept()
        self.assertEqual(r['status'],'compensated')
        self.assertEqual(self.event_place(),(ORIG,ORIG_END))
        self.assertEqual(self.state(),'scheduled')

    def test_14_compensation_impossible_requires_human_review(self):
        def compete():
            self.m.add_appointment('bruno','v1','consulta')
            self.g.add(CAL,'demo:block-origin',ORIG,ORIG_END)
        self.s.after_put_hook=compete
        r=self.accept()
        self.assertEqual(r['status'],'manual_review')
        self.assertTrue(r['manual_review_required'])
        self.assertEqual(self.state(),'scheduled')
        self.assertEqual(len(self.s.pending_review()),1)

    def test_15_wrong_calendar_forbidden(self):
        with self.assertRaises(ScheduleError):self.accept(calendar_id='demo:another')

    def test_16_live_calendar_ids_forbidden(self):
        with self.assertRaises(ScheduleError):self.accept(calendar_id='user@gmail.com')
        with self.assertRaises(ScheduleError):self.accept(event_id='real_event')

    def test_17_recurrence_blocked(self):
        self.g.events[(CAL,EVENT)]['recurrence']=['RRULE:FREQ=WEEKLY']
        with self.assertRaises(CalendarConflict):self.accept()

    def test_18_attendees_blocked(self):
        self.g.events[(CAL,EVENT)]['attendees']=[{'email':'demo@example.com'}]
        with self.assertRaises(CalendarConflict):self.accept()

    def test_19_wrong_patient_blocked(self):
        with self.assertRaises(ScheduleError):self.accept(patient_id='bruno')

    def test_20_expired_menu_blocked(self):
        with self.assertRaises(ScheduleError):self.accept(now='2026-10-20T11:00:00-03:00')
        self.assertEqual(self.event_place(),(ORIG,ORIG_END))

    def test_21_different_time_option(self):
        self.assertEqual(self.accept(number=2)['status'],'completed')
        self.assertEqual(self.event_place(),(OTHER,OTHER_END))

    def test_22_external_unavailable_aborts_new_attempt(self):
        self.g.failed_reads=True
        with self.assertRaises(CalendarUncertain):self.accept()
        self.assertEqual(self.count(),1)

    def test_23_prepared_request_excludes_competing_request(self):
        with patch.object(self.s,'reconcile_demo',return_value={'status':'prepared'}):
            self.accept()
        with self.assertRaises((sqlite3.IntegrityError,ScheduleError)):
            self.accept(request='demo:r2',number=2)

    def test_24_audit_has_only_technical_fields(self):
        self.accept()
        row=dict(self.m.con.execute('SELECT * FROM nexus_sync_ops').fetchone())
        self.assertNotIn('name',row)
        self.assertNotIn('phone',row)
        self.assertNotIn('procedure',row)

    def test_25_conservative_on_unexpected_change(self):
        with patch.object(self.s, 'reconcile_demo',return_value={'status':'prepared'}):
            self.accept()
        self.g.events[(CAL,EVENT)]['start']={'dateTime':OTHER}
        self.g.events[(CAL,EVENT)]['end']={'dateTime':OTHER_END}
        self.assertEqual(self.s.reconcile_demo('demo:r1')['status'],'manual_review')

    def test_26_restart_db_persists_operation(self):
        with patch.object(self.s,'reconcile_demo',return_value={'status':'prepared'}):
            self.accept()
        self.m.close()
        self.m=NexusMotor(self.file)
        self.menu=NexusConecta(self.m)
        self.s=NexusSyncV08(self.m,self.menu,self.g,{'dentista':CAL})
        self.assertEqual(self.s.reconcile_demo('demo:r1')['status'],'completed')

    def test_27_already_compensated_no_retry(self):
        self.s.after_put_hook=lambda:self.g.add(CAL,'demo:block',START,END)
        result=self.accept()
        self.assertEqual(result['status'],'compensated')
        self.assertEqual(self.s.reconcile_demo('demo:r1')['status'],'compensated')
        self.assertEqual(self.g.put_count,2)

    def test_28_empty_write_attempt_does_not_send_message(self):
        self.assertEqual(self.accept()['messages_sent'],0)

    def test_29_adapted_event_carries_private_operation_marker(self):
        self.accept()
        ev=self.g.get(CAL,EVENT)
        self.assertTrue(ev['extendedProperties']['private']['nexus_demo_operation'])

    def test_30_same_patient_cannot_move_twice(self):
        self.assertEqual(self.accept()['status'],'completed')
        with self.assertRaises(ScheduleError):self.accept(request='demo:r2',number=2)


class TestHttpAdapter(unittest.TestCase):
    def test_31_default_write_disabled(self):
        g=GoogleEventsWriteAdapter(allowed_calendar_id='demo-calendar@group.calendar.google.com', token='TESTE')
        with self.assertRaises(ScheduleError):g.put(g.allowed,'x',{'a':1},if_match='"v1"')

    def test_32_primary_forbidden(self):
        with self.assertRaises(ScheduleError):GoogleEventsWriteAdapter(allowed_calendar_id='primary')

    def test_33_http_has_ifmatch_and_put(self):
        history=[]
        def spy(*args):
            history.append(args)
            return {'etag':'"v2"'}
        g=GoogleEventsWriteAdapter(allowed_calendar_id='demo-calendar@group.calendar.google.com',
                                   token='TESTE',enable_write=True,http=spy)
        g.put(g.allowed,'ev',{'start':{'dateTime':START}},if_match='"v1"')
        self.assertEqual(history[0][0],'PUT')
        self.assertEqual(history[0][3]['If-Match'],'"v1"')

    def test_34_http_blocks_unlisted_calendar(self):
        g=GoogleEventsWriteAdapter(allowed_calendar_id='demo-calendar@group.calendar.google.com',
                                   enable_write=True,token='TESTE',http=lambda *a:None)
        with self.assertRaises(ScheduleError):g.get('outra@group.calendar.google.com','ev')

    def test_35_http_occupied_ignores_moving_event(self):
        def spy(method,url,*args):
            return {'items':[{'id':'moving','start':{'dateTime':START},
                'end':{'dateTime':END},'status':'confirmed'}]}
        g=GoogleEventsWriteAdapter(allowed_calendar_id='demo-calendar@group.calendar.google.com',
                                   token='TESTE',http=spy)
        self.assertFalse(g.occupied(g.allowed,START,END,ignore_event_id='moving'))
        self.assertTrue(g.occupied(g.allowed,START,END))

    def test_36_http_invalid_list_fail_closed(self):
        g=GoogleEventsWriteAdapter(allowed_calendar_id='demo-calendar@group.calendar.google.com',
                                   token='TESTE',http=lambda *a: {'items':'wrong'})
        with self.assertRaises(CalendarUncertain):g.occupied(g.allowed,START,END)

    def test_37_http_url_encode(self):
        g=GoogleEventsWriteAdapter(allowed_calendar_id='demo-calendar@group.calendar.google.com')
        url=g._url(g.allowed,'ev/a')
        self.assertIn('ev%2Fa',url)

    def test_38_http_requires_etag(self):
        g=GoogleEventsWriteAdapter(allowed_calendar_id='demo-calendar@group.calendar.google.com',
                                   enable_write=True)
        with self.assertRaises(ScheduleError):g.put(g.allowed,'ev',{},if_match='')

if __name__=='__main__':unittest.main()
