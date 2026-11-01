"""Offline ingest/transaction contract doubles, not real PostgreSQL or Google."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
import copy
import json
import unittest
from unittest.mock import patch

from nexus_adaptacao import family_pilot_pg as p
from nexus_adaptacao.calendar_write_candidate import WriteIntent
from nexus_adaptacao.family_calendar_write_pg import BookingBinding, FamilyCalendarWritePG, CalendarJournalRejected
import test_family_confirmation_provenance as provenance
from test_family_pilot_pg import offline_service_connection, event, PHONE, PATIENT
from test_family_pilot_offer_snapshot import KEY, TTL, NOW
from test_family_calendar_write_pg import guard_sql


class Cursor(provenance.CaptureCursor):
    def __init__(self):
        super().__init__()
        self.journal = {}; self.event_rows = {}; self.fail_journal = False

    def execute(self, sql, args=()):
        if getattr(self,'calendar_scope',False): guard_sql(self,sql)
        normalized = ' '.join(sql.split())
        if normalized.startswith('SELECT binding_json,state,revision,event_id,etag'):
            self.calls.append((sql,args)); self.result = [self.journal[args]] if args in self.journal else []; return
        if normalized.startswith('SELECT b.confirmation_event_digest'):
            self.calls.append((sql,args))
            proof = self.proofs.get(args[:2]); self.result = []
            if proof and proof[0] == args[2]:
                e = self.event_rows.get((args[0], proof[1]))
                if e and e[2] == args[2]: self.result = [(proof[1],proof[2],e[5],e[3],e[4])]
            return
        if normalized.startswith('INSERT INTO nexus_family_calendar_writes'):
            if self.fail_journal: raise RuntimeError('offline journal failure')
            self.calls.append((sql,args))
            self.journal[args[:2]] = (args[6],'staged',0,None,None); return
        super().execute(sql,args)
        if sql.startswith('INSERT INTO nexus_family_pilot_events'): self.event_rows[args[:2]] = args


class Connection(provenance.Connection):
    def __enter__(self):
        self.cur._begun=False; self.cur._prepared=False
        self.extra = copy.deepcopy((self.cur.journal,self.cur.event_rows))
        return super().__enter__()

    def __exit__(self, typ, value, tb):
        if typ: self.cur.journal,self.cur.event_rows = self.extra
        return super().__exit__(typ,value,tb)


class CalendarGateTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket','socket.create_connection'):
            blocker=patch(target,side_effect=AssertionError('Network forbidden'))
            blocker.start(); self.addCleanup(blocker.stop)
        self.cur=Cursor(); self.clinic='fixture-clinic'
        self.contact=p._digest(KEY,'family_contact',self.clinic,PATIENT)
        self.key=(self.clinic,self.contact); self.counter=0; self.locked=False
        self.cur.sessions[self.key]=dict(stage='exams',motive='fixture',visit_kind='first',
            exams=None,exam_kind=None,selected_slot=None,offer_snapshot=None)
        intent=WriteIntent(self.clinic,'fixture@example.invalid','professional','unit',
            'booking','operation','create',NOW+timedelta(days=1),NOW+timedelta(days=1,minutes=30))
        self.template=BookingBinding(intent,'google-approved-slot',self.contact,'0'*64,'0'*64,
            'approved-map-v1','persisted-google-availability-v1')
        def forbidden(*a,**k): self.fail('No connection/provider execution during ingest')
        self.adapter=FamilyCalendarWritePG(forbidden,forbidden,forbidden,enabled=True)

    def options(self,cur):
        self.assertTrue(self.locked)
        self.assertTrue(cur._begun)
        return (('Approved test interval',self.template),)

    def begin(self,cur):
        self.assertTrue(self.locked)
        self.assertIs(cur,self.cur)
        cur._begun=True; cur.calendar_scope=True

    def prepare(self,cur,binding):
        self.assertTrue(cur._begun)
        self.assertTrue(self.check(cur,binding))
        proof=cur.proofs.get((binding.intent.clinic_id,binding.slot_id))
        self.assertIsNotNone(proof)
        self.assertEqual(proof[:2],(binding.contact_digest,binding.source_event_digest))
        cur._prepared=True

    def check(self,cur,binding):
        self.assertTrue(self.locked)
        return binding.intent == self.template.intent and binding.mapping_revision == self.template.mapping_revision

    def record_selection(self,cur,offer,slot,event_digest,selected_at):
        # Scope fixture only; actual persistent proof is covered by provider tests.
        self.assertEqual(slot,self.template.slot_id)
        self.assertIsNotNone(selected_at.tzinfo)

    def revalidate_selection(self,cur,binding,offer):
        self.assertIn('selected_at',offer)
        return True

    @contextmanager
    def provider(self,clinic,digest):
        self.assertEqual((clinic,digest),self.key)
        self.locked=True
        try: yield self
        finally:
            self.assertTrue(self.conn.committed or self.conn.rolled_back)
            self.locked=False

    def raw(self,text,kind='text',identity=None):
        self.counter+=1
        data=json.loads(event(text=text,identity=identity or 'wamid.gate.'+str(self.counter)))
        if kind!='text':
            msg=data['entry'][0]['changes'][0]['value']['messages'][0]
            msg.pop('text'); msg['type']='interactive'
            msg['interactive']={'type':kind,kind:{'id':text}}
        return json.dumps(data).encode()

    def ingest(self,raw,**kwargs):
        self.conn=Connection(self.cur)
        args=dict(calendar_enabled=True,calendar_provider=self.provider,calendar_adapter=self.adapter)
        args.update(kwargs)
        with offline_service_connection(lambda *a,**k:self.conn), \
             patch('nexus_adaptacao.family_pilot_window.phase',return_value='open'):
            return p.ingest_pilot_message(raw,clinic_id=self.clinic,digest_key=KEY,
                test_phone_number_id=PHONE,dsn='postgresql://offline',offer_ttl_seconds=TTL,**args)

    def select(self):
        result=self.ingest(self.raw('2'))
        self.assertNotIn('ficticio',result['reply'])
        offer=json.loads(self.cur.sessions[self.key]['offer_snapshot'])
        self.assertEqual(offer['options'][0][0],self.template.slot_id)
        self.ingest(self.raw(p._offer_code(offer,'preference:mode:any','preference',KEY),'button_reply'))
        offer=json.loads(self.cur.sessions[self.key]['offer_snapshot'])
        self.ingest(self.raw(p._offer_code(offer,self.template.slot_id,'select',KEY),'list_reply'))
        return offer

    def test_missing_mapping_never_offers_fictional_slots(self):
        result=self.ingest(self.raw('2'),calendar_provider=None,calendar_adapter=None)
        self.assertIn('indisponivel',result['reply'])
        self.assertIsNone(self.cur.sessions[self.key]['offer_snapshot'])
        self.assertFalse(self.cur.bookings); self.assertFalse(self.cur.journal)

    def test_default_off_ignores_provider_and_retains_legacy_menu(self):
        result=self.ingest(self.raw('2'),calendar_enabled=False,
            calendar_provider=lambda *a:self.fail('disabled provider called'))
        self.assertIn('SIMULACAO',result['reply'])
        offer=json.loads(self.cur.sessions[self.key]['offer_snapshot'])
        self.assertEqual(offer['options'],[list(x) for x in p.SLOTS])
        self.assertNotIn('calendar_bindings',offer)

    def test_confirmation_stages_same_transaction_holds_outbox_and_deduplicates(self):
        offer=self.select()
        raw=self.raw(p._offer_code(offer,self.template.slot_id,'confirm',KEY),'button_reply')
        result=self.ingest(raw)
        self.assertIsNone(result['reply']); self.assertIsNone(result['sender'])
        self.assertTrue(self.conn.committed)
        row=self.cur.event_rows[(self.clinic,result['event_digest'])]
        self.assertEqual(row[3:],('',None,'none'))
        journal=self.cur.journal[(self.clinic,'operation')]
        self.assertEqual(journal[1],'staged')
        binding=json.loads(journal[0])
        self.assertEqual(binding['source_event_digest'],result['event_digest'])
        self.assertFalse(self.ingest(raw)['new'])
        self.assertEqual(len(self.cur.journal),1)
        later=self.ingest(self.raw('NEXUS PILOTO'))
        self.assertNotIn('CONFIRMADA',later['reply'])
        self.assertEqual(len(self.cur.journal),1)

    def test_journal_failure_rolls_back_booking_event_and_session(self):
        offer=self.select(); self.cur.fail_journal=True
        before=copy.deepcopy(self.cur.events)
        with self.assertRaisesRegex(RuntimeError,'journal failure'):
            self.ingest(self.raw(p._offer_code(offer,self.template.slot_id,'confirm',KEY),'button_reply'))
        self.assertTrue(self.conn.rolled_back)
        self.assertFalse(self.cur.bookings); self.assertFalse(self.cur.journal)
        self.assertEqual(self.cur.events,before)
        self.assertEqual(self.cur.sessions[self.key]['stage'],'confirm')

    def test_mapping_change_rejected_without_booking(self):
        offer=self.select()
        self.template=replace(self.template,intent=replace(self.template.intent,calendar_id='other@example.invalid'))
        with self.assertRaises(CalendarJournalRejected):
            self.ingest(self.raw(p._offer_code(offer,self.template.slot_id,'confirm',KEY),'button_reply'))
        self.assertFalse(self.cur.bookings); self.assertFalse(self.cur.journal)

    def test_legacy_offer_not_promoted_to_google(self):
        self.ingest(self.raw('2'),calendar_enabled=False)
        offer=json.loads(self.cur.sessions[self.key]['offer_snapshot'])
        with self.assertRaises(CalendarJournalRejected):
            self.ingest(self.raw(p._offer_code(offer,offer['options'][0][0],'select',KEY),'list_reply'))
        self.assertFalse(self.cur.bookings)

    def test_naive_dates_rejected_before_offer(self):
        self.template=replace(self.template,intent=replace(self.template.intent,start=NOW.replace(tzinfo=None)))
        with self.assertRaises(CalendarJournalRejected): self.ingest(self.raw('2'))
        self.assertIsNone(self.cur.sessions[self.key]['offer_snapshot'])

    def test_disabled_journal_rejected_before_ingest(self):
        self.adapter._enabled=False
        with self.assertRaises(CalendarJournalRejected): self.ingest(self.raw('2'))
        self.assertFalse(self.cur.events)

    def test_provider_cannot_suppress_failed_transaction_and_authorize_ack(self):
        offer=self.select(); self.cur.fail_journal=True
        @contextmanager
        def suppressing_provider(*args):
            with self.provider(*args) as calendar:
                try: yield calendar
                except RuntimeError: pass
        with self.assertRaisesRegex(RuntimeError,'journal failure'):
            self.ingest(self.raw(p._offer_code(offer,self.template.slot_id,'confirm',KEY),
                'button_reply'),calendar_provider=suppressing_provider)
        self.assertTrue(self.conn.rolled_back)
        self.assertFalse(self.cur.bookings); self.assertFalse(self.cur.journal)

    def test_provider_cannot_suppress_lost_commit_ack(self):
        offer=self.select()
        class LostCommitAck(Connection):
            def __exit__(self, typ, value, tb):
                result=super().__exit__(typ,value,tb)
                if typ is None: raise RuntimeError('offline lost commit ACK')
                return result
        @contextmanager
        def suppressing_provider(*args):
            with self.provider(*args) as calendar:
                try: yield calendar
                except RuntimeError: pass
        with patch(__name__+'.Connection',LostCommitAck), self.assertRaisesRegex(RuntimeError,'lost commit ACK'):
            self.ingest(self.raw(p._offer_code(offer,self.template.slot_id,'confirm',KEY),
                'button_reply'),calendar_provider=suppressing_provider)
        self.assertTrue(self.conn.committed)
        self.assertEqual(self.cur.journal[(self.clinic,'operation')][1],'staged')
        self.assertEqual(list(self.cur.event_rows.values())[-1][3:],('',None,'none'))


if __name__=='__main__': unittest.main()
