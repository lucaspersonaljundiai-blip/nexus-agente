"""Real PG-flow functions with SQL/transport doubles: no live database/provider."""
import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone, date
import json
import unittest
from unittest.mock import patch

from nexus_adaptacao import family_pilot_pg as p
from nexus_adaptacao.preference_polls import preference_values, matches_preference
from nexus_adaptacao.family_calendar_write_pg import CalendarJournalRejected
import test_family_pilot_calendar_gate as gate
from test_family_pilot_offer_snapshot import KEY, NOW, TTL


class Tests(unittest.TestCase):
    def setUp(self):
        self.g=gate.CalendarGateTests();self.g.setUp();self.addCleanup(self.g.doCleanups)
        self.items=[]
        for n,delta in enumerate((timedelta(days=1),timedelta(days=1,hours=1),timedelta(days=2))):
            start=NOW+delta
            intent=replace(self.g.template.intent,booking_id='booking'+str(n),
                operation_id='operation'+str(n),start=start,end=start+timedelta(minutes=30))
            self.items.append(('Misleading label '+str(n),replace(self.g.template,intent=intent,slot_id='slot'+str(n))))
        self.g.options=lambda cur:tuple(self.items)
        self.g.check=lambda cur,b: any(b.intent==x.intent and b.mapping_revision==x.mapping_revision for _,x in self.items)
        self.selected=[]
        self.g.record_selection=lambda *args:self.selected.append(args)
        self.g.ingest(self.g.raw('2'))

    def offer(self):return json.loads(self.g.cur.sessions[self.g.key]['offer_snapshot'])
    def click(self,value,*,offer=None,kind='button_reply'):
        offer=offer or self.offer();step=offer['preference']['step']
        code=p._offer_code(offer,'preference:'+step+':'+value,'preference',KEY)
        return self.g.ingest(self.g.raw(code,kind))
    def no_booking(self):
        self.assertFalse(self.g.cur.bookings);self.assertFalse(self.g.cur.journal)
    def test_mode_menu_is_persisted_hmac_not_selection(self):
        o=self.offer();self.assertEqual(o['preference'],{'step':'mode'})
        self.assertEqual([x[0] for x in o['preference_choices']],['day','time','any'])
        self.assertEqual(o['ttl_seconds'],TTL);self.no_booking();self.assertFalse(self.selected)
    def test_day_uses_aware_start_not_label_and_filters_exact_bindings(self):
        first=self.offer()['id'];self.click('day');days=self.offer()
        self.assertEqual(days['preference_choices'],[['2026-10-25','domingo, 25/10/2026'],['2026-10-26','segunda, 26/10/2026']])
        self.assertNotEqual(first,days['id']);self.click('2026-10-25')
        o=self.offer();self.assertEqual([x[0] for x in o['options']],['slot0','slot1'])
        self.assertEqual(set(o['calendar_bindings']),{'slot0','slot1'});self.no_booking();self.assertFalse(self.selected)
    def test_time_is_day_or_time_not_intersection(self):
        self.click('time');self.assertEqual(self.offer()['preference_choices'],[['09:00','09:00'],['10:00','10:00']])
        self.click('09:00');o=self.offer();self.assertEqual([x[0] for x in o['options']],['slot0','slot2'])
        self.assertEqual(o['preference'],{'step':'slots','mode':'time','value':'09:00'})
    def test_no_preference_explicit_then_selection_still_requires_confirm(self):
        self.click('any');o=self.offer();self.assertEqual(len(o['options']),3)
        self.g.ingest(self.g.raw(p._offer_code(o,'slot0','select',KEY),'list_reply'))
        self.assertEqual(self.g.cur.sessions[self.g.key]['stage'],'confirm');self.assertEqual(len(self.selected),1);self.no_booking()
    def test_old_mode_and_value_buttons_cannot_choose_slot(self):
        old=self.offer();self.click('day');day=self.offer();self.click('2026-10-25')
        self.click('2026-10-25',offer=day)
        self.assertEqual(self.offer()['preference'],{'step':'mode'});self.assertFalse(self.selected)
        self.click('day',offer=old);self.assertEqual(self.offer()['preference'],{'step':'mode'});self.no_booking()
    def test_old_actual_select_action_cannot_bypass_preference(self):
        o=self.offer();self.g.ingest(self.g.raw(p._offer_code(o,'slot0','select',KEY),'list_reply'))
        self.assertEqual(self.offer()['preference'],{'step':'mode'});self.assertFalse(self.selected);self.no_booking()
    def test_removed_preference_does_not_silently_choose_any(self):
        self.click('time');self.items=self.items[:1];result=self.click('10:00')
        self.assertIn('Não há vagas para essa preferência',result['reply'])
        self.assertEqual(self.offer()['preference'],{'step':'mode'});self.no_booking()
    def test_expired_and_foreign_snapshot_restart_without_selection(self):
        o=self.offer();self.g.cur.now+=timedelta(seconds=TTL)
        self.click('day',offer=o);self.assertNotEqual(self.offer()['id'],o['id']);self.assertFalse(self.selected)
        foreign=self.offer();foreign['contact']='f'*64
        self.g.cur.sessions[self.g.key]['offer_snapshot']=json.dumps(foreign)
        self.click('any',offer=foreign);self.assertEqual(self.offer()['contact'],self.g.contact);self.no_booking()
    def test_changed_window_does_not_reuse_preference(self):
        o=self.offer();self.g.cur.window=(NOW+timedelta(seconds=1),NOW+timedelta(hours=1))
        self.click('day',offer=o);self.assertNotEqual(self.offer()['id'],o['id']);self.no_booking()
    def test_provider_failure_rolls_back_preference_transition(self):
        original=copy.deepcopy(self.g.cur.sessions)
        self.g.options=lambda cur: (_ for _ in ()).throw(CalendarJournalRejected('fixture'))
        with self.assertRaises(CalendarJournalRejected):self.click('day')
        self.assertEqual(original,self.g.cur.sessions);self.no_booking()
    def test_text_cannot_choose_preference(self):
        o=self.offer();self.click('any',kind='text')
        self.assertEqual(self.offer()['id'],o['id']);self.no_booking()
    def test_back_generates_new_preference_and_old_confirmation_invalid(self):
        self.click('any');o=self.offer()
        self.g.ingest(self.g.raw(p._offer_code(o,'slot0','select',KEY),'list_reply'))
        self.g.ingest(self.g.raw(p._offer_code(o,'slot0','back',KEY),'button_reply'))
        self.assertEqual(self.offer()['preference'],{'step':'mode'});self.assertNotEqual(self.offer()['id'],o['id'])
        self.g.ingest(self.g.raw(p._offer_code(o,'slot0','confirm',KEY),'button_reply'));self.no_booking()
    def test_subtype_corruption_and_combined_priority_fail_closed(self):
        for pref in ({'step':'slots','mode':'day','value':'2026-10-25','time':'09:00'},
                     {'step':'unknown'}, {'step':'mode','value':'day'}):
            session=copy.deepcopy(self.g.cur.sessions[self.g.key]);o=self.offer();o['preference']=pref
            session['offer_snapshot']=json.dumps(o)
            self.assertIsNone(p._read_offer(session,*self.g.key,NOW))
        with self.assertRaises(ValueError):matches_preference(NOW,day=date(2026,10,24),time='09:00')
    def test_timezone_boundary_and_naive_denial(self):
        instant=datetime(2026,10,25,1,tzinfo=timezone.utc)
        self.assertEqual(preference_values([instant],mode='day')[0][0],'2026-10-24')
        self.assertEqual(preference_values([instant],mode='time')[0][0],'22:00')
        with self.assertRaises(ValueError):preference_values([instant.replace(tzinfo=None)],mode='day')
    def test_preference_ttl_ceiling_not_two_hour_permission(self):
        self.g.cur.sessions[self.g.key]['stage']='exams'
        self.g.conn=gate.Connection(self.g.cur)
        with self.g.provider(*self.g.key),self.g.conn:
            self.g.begin(self.g.cur)
            p._menu(self.g.cur,*self.g.key,self.g.cur.sessions[self.g.key],offer_ttl_seconds=7200,
                digest_key=KEY,reply_plan={},_calendar=self.g)
        self.assertEqual(self.offer()['ttl_seconds'],300)

if __name__=='__main__':unittest.main()
