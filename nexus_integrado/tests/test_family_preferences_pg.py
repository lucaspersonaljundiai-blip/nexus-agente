"""Actual ingest/session/offer integration; DBAPI/READ doubles, no external I/O."""
import copy,json,unittest
from datetime import timedelta
from dataclasses import replace
from unittest.mock import patch
import test_family_pilot_calendar_gate as fixture
from test_family_pilot_offer_snapshot import KEY,TTL
from nexus_adaptacao import family_pilot_pg as p
from nexus_adaptacao.family_preferences_pg import ZONE
from nexus_adaptacao.family_calendar_pilot_composition import FamilyCalendarPilotComposition

class PreferencesTests(unittest.TestCase):
    def setUp(self):
        self.g=fixture.CalendarGateTests();self.g.setUp();self.addCleanup(self.g.doCleanups)
    def send(self,text,kind='text',**kw):return self.g.ingest(self.g.raw(text,kind),preference_enabled=True,**kw)
    def offer(self):return json.loads(self.g.cur.sessions[self.g.key]['offer_snapshot'])
    def click(self,value):
        o=self.offer();return self.send(p._offer_code(o,value,'select',KEY),'button_reply')
    def empty(self):
        self.assertFalse(self.g.cur.bookings);self.assertFalse(self.g.cur.journal)
    def test_question_before_offer_dedup_and_any_not_confirmation(self):
        raw=self.g.raw('2');self.g.ingest(raw,preference_enabled=True)
        self.assertEqual(self.g.cur.sessions[self.g.key]['stage'],'preference_kind')
        self.assertNotIn('calendar_bindings',self.offer());self.empty()
        before=copy.deepcopy(self.g.cur.sessions)
        self.assertFalse(self.g.ingest(raw,preference_enabled=True)['new']);self.assertEqual(before,self.g.cur.sessions)
        self.click('any');o=self.offer();self.assertEqual(o['preference'],{'mode':'any','value':None});self.empty()
        self.send(p._offer_code(o,self.g.template.slot_id,'select',KEY),'list_reply');self.empty()
        self.assertEqual(self.g.cur.sessions[self.g.key]['stage'],'confirm')
        self.send(p._offer_code(self.offer(),self.g.template.slot_id,'confirm',KEY),'button_reply')
        self.assertEqual(len(self.g.cur.journal),1)
    def test_day_time_and_changed_availability_do_not_fall_back(self):
        self.send('2');self.click('day');day=self.g.template.intent.start.astimezone(ZONE).date().isoformat()
        self.assertEqual(self.offer()['options'][0][0],day);self.click(day)
        self.assertEqual(self.offer()['preference'],{'mode':'day','value':day});self.empty()
        self.send('PREFERENCIA');self.click('time');value=self.g.template.intent.start.astimezone(ZONE).strftime('%H:%M')
        self.assertEqual(self.offer()['options'][0][0],value)
        # Availability changed after preference menu: no hidden/unfiltered offer.
        self.g.template=replace(self.g.template,intent=replace(self.g.template.intent,start=self.g.template.intent.start+timedelta(hours=1),end=self.g.template.intent.end+timedelta(hours=1)))
        self.click(value);self.assertIsNone(self.g.cur.sessions[self.g.key]['offer_snapshot']);self.empty()
    def test_change_invalidates_old_selection_and_confirmation(self):
        self.send('2');self.click('any');o=self.offer()
        self.send(p._offer_code(o,self.g.template.slot_id,'select',KEY),'list_reply')
        old=p._offer_code(self.offer(),self.g.template.slot_id,'confirm',KEY)
        self.send('PREFERENCIA');current=self.offer();self.send(old,'button_reply')
        self.assertEqual(current,self.offer());self.empty()
    def test_invalid_typed_foreign_expired_and_disabled_inputs(self):
        self.send('2');o=self.offer();code=p._offer_code(o,'any','select',KEY)
        self.send(code);self.send('day');self.assertEqual(o,self.offer());self.empty()
        foreign=dict(o,contact='b'*64)
        self.send(p._offer_code(foreign,'any','select',KEY),'button_reply');self.assertEqual(o,self.offer())
        self.g.cur.now+=timedelta(seconds=TTL)
        self.send(code,'button_reply');self.assertNotEqual(o['id'],self.offer()['id']);self.empty()
        before=copy.deepcopy(self.g.cur.sessions)
        self.g.ingest(self.g.raw('PREFERENCIA'),preference_enabled=False)
        self.assertEqual(before,self.g.cur.sessions)
    def test_missing_read_and_consent_never_advance(self):
        self.g.options=lambda cur:()
        self.send('2');self.assertIsNone(self.g.cur.sessions[self.g.key]['offer_snapshot']);self.empty()
        before=copy.deepcopy(self.g.cur.sessions)
        execute=self.g.cur.execute
        def revoked(sql,args=()):
            if sql.startswith('SELECT role,consent_confirmed'):
                self.g.cur.result=[('PAI',False)];return
            return execute(sql,args)
        with patch.object(self.g.cur,'execute',side_effect=revoked),patch('nexus_adaptacao.family_preferences_pg.prompt') as prompt:
            self.send('PREFERENCIA');prompt.assert_not_called()
        self.assertEqual(before,self.g.cur.sessions);self.empty()
    def test_five_available_days_are_readable_and_filter_to_one(self):
        template=self.g.template
        templates=[replace(template,slot_id='slot'+str(n),intent=replace(template.intent,
            start=template.intent.start+timedelta(days=n),end=template.intent.end+timedelta(days=n))) for n in range(5)]
        self.g.options=lambda cur:tuple(('Test slot '+str(n),t) for n,t in enumerate(templates))
        self.g.check=lambda cur,binding:binding in templates
        self.send('2');self.click('day');self.assertEqual(len(self.offer()['options']),5)
        value=self.offer()['options'][-1][0];self.click(value)
        self.assertEqual([v[0] for v in self.offer()['options']],['slot4']);self.empty()
    def test_old_unfiltered_offer_is_not_promoted_when_gate_enabled(self):
        self.g.ingest(self.g.raw('2'));o=self.offer()
        self.send(p._offer_code(o,self.g.template.slot_id,'select',KEY),'list_reply')
        self.assertEqual(self.g.cur.sessions[self.g.key]['stage'],'preference_kind');self.empty()
    def test_event_failure_rolls_back_preference_transition(self):
        self.send('2');before=copy.deepcopy(self.g.cur.sessions);self.g.cur.fail_event=True
        with self.assertRaises(RuntimeError):self.click('day')
        self.assertEqual(before,self.g.cur.sessions);self.empty()
    def test_composition_default_and_explicit_gate(self):
        for enabled in (False,True):
            comp=FamilyCalendarPilotComposition(calendar_provider=self.g.provider,calendar_adapter=self.g.adapter,enabled=True,preference_enabled=enabled)
            with patch('nexus_adaptacao.family_calendar_pilot_composition.ingest_pilot_message',return_value={}) as call:
                comp.ingest(b'fixture',clinic_id='clinic',digest_key=KEY,test_phone_number_id='fixture',dsn='offline',offer_ttl_seconds=TTL)
            self.assertIs(call.call_args.kwargs['preference_enabled'],enabled)
