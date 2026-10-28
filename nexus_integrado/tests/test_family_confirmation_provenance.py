"""Offline SQL-contract doubles; no real PG, HMAC-host, ACL or Google proof."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from nexus_adaptacao import family_pilot_pg as p
from test_family_pilot_pg import event, PHONE, PATIENT
from test_family_pilot_post_insert_deadline import DeadlineCursor
from test_family_pilot_offer_snapshot import KEY, TTL


class CaptureCursor(DeadlineCursor):
    def __init__(self):
        super().__init__()
        self.proofs = {}; self.events = {}; self.proof_savepoint = None
        self.fail_event = False; self.fail_schema = False

    def __enter__(self): return self
    def __exit__(self, *args): return False

    def execute(self, sql, args=()):
        if sql.startswith(('CREATE ', 'ALTER ')):
            raise AssertionError('Request attempted DDL')
        if sql.startswith('SELECT\n        s.clinic_id,') and sql.rstrip().endswith('WHERE FALSE'):
            self.calls.append((sql,args)); self.result=[]; return
        if sql.startswith('SELECT confirmation_event_digest,confirmation_offer_snapshot'):
            self.calls.append((sql,args))
            if self.fail_schema:
                error = RuntimeError('synthetic missing migration')
                error.sqlstate = '42703'
                raise error
            self.result=[]; return
        if sql.startswith('SELECT role,consent_confirmed'):
            self.calls.append((sql,args)); self.result=[('PAI',True)]; return
        if sql.startswith('SELECT reply_text FROM nexus_family_pilot_events'):
            self.calls.append((sql,args)); self.result=[(self.events[args],)] if args in self.events else []; return
        if sql.startswith('INSERT INTO nexus_family_pilot_audit'):
            self.calls.append((sql,args)); return
        if sql.startswith('INSERT INTO nexus_family_pilot_events'):
            self.calls.append((sql,args))
            if self.fail_event: raise RuntimeError('synthetic event failure')
            self.events[args[:2]]=args[3]; return
        if sql.startswith('SAVEPOINT '): self.proof_savepoint=copy.deepcopy(self.proofs)
        if sql.startswith('ROLLBACK TO SAVEPOINT '): self.proofs=copy.deepcopy(self.proof_savepoint)
        captured = sql.startswith('INSERT INTO nexus_family_pilot_bookings') and 'confirmation_event_digest' in sql
        if captured and self.fail_schema: raise RuntimeError('synthetic missing migration')
        super().execute(sql,args)
        if captured and self.rowcount == 1:
            self.proofs[args[:2]]=(args[2],args[7],args[8])


class Connection:
    def __init__(self, cur): self.cur=cur; self.committed=False; self.rolled_back=False
    def cursor(self): return self.cur
    def __enter__(self):
        self.before=copy.deepcopy((self.cur.bookings,self.cur.sessions,self.cur.proofs,self.cur.events)); return self
    def __exit__(self, typ, value, tb):
        if typ:
            self.cur.bookings,self.cur.sessions,self.cur.proofs,self.cur.events=self.before
            self.rolled_back=True
        else: self.committed=True
        return False


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.cur=CaptureCursor(); self.clinic='fixture-clinic'
        self.contact=p._digest(KEY,'family_contact',self.clinic,PATIENT)
        self.key=(self.clinic,self.contact)
        self.cur.sessions[self.key]=dict(stage='exams',motive='fixture',visit_kind='first',
            exams=None,exam_kind=None,selected_slot=None,offer_snapshot=None)
        p._patient_turn(self.cur,*self.key,'2',offer_ttl_seconds=TTL,digest_key=KEY)
        self.raw_offer=self.cur.sessions[self.key]['offer_snapshot']
        self.offer=json.loads(self.raw_offer); self.slot=self.offer['options'][0][0]
        p._patient_turn(self.cur,*self.key,p._offer_code(self.offer,self.slot,'select',KEY),
            input_kind='list_reply',offer_ttl_seconds=TTL,digest_key=KEY)
        raw=json.loads(event(identity='wamid.fixture.confirm'))
        msg=raw['entry'][0]['changes'][0]['value']['messages'][0]
        msg.pop('text'); msg['type']='interactive'
        msg['interactive']={'type':'button_reply','button_reply':{
            'id':p._offer_code(self.offer,self.slot,'confirm',KEY)}}
        self.raw=json.dumps(raw).encode()

    def ingest(self, **kw):
        self.conn=Connection(self.cur)
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service',
                   return_value=self.conn), \
             patch('nexus_adaptacao.family_pilot_window.phase',return_value='open'):
            return p.ingest_pilot_message(self.raw,clinic_id=self.clinic,digest_key=KEY,
                test_phone_number_id=PHONE,dsn='postgresql://fixture-not-connected',
                offer_ttl_seconds=TTL,**kw)

    def test_captured_exact_offer_structure_and_actual_ingest_event_then_replay(self):
        result=self.ingest(capture_confirmation=True)
        self.assertTrue(self.conn.committed)
        contact,digest,snapshot=self.cur.proofs[(self.clinic,self.slot)]
        self.assertEqual(contact,self.contact)
        self.assertEqual(digest,result['event_digest'])
        self.assertEqual(json.loads(snapshot),self.offer)
        self.assertEqual(snapshot,json.dumps(self.offer,sort_keys=True,separators=(',',':'),ensure_ascii=True))
        self.assertNotIn(PATIENT,snapshot)
        self.assertIn((self.clinic,digest),self.cur.events)
        self.assertFalse(result['real_booking'])
        original=copy.deepcopy(self.cur.proofs)
        self.assertFalse(self.ingest(capture_confirmation=True)['new'])
        self.assertEqual(self.cur.proofs,original)
        self.assertEqual(sum(sql.startswith('INSERT INTO nexus_family_pilot_bookings') for sql,_ in self.cur.calls),1)

    def test_default_off_keeps_original_insert_without_columns(self):
        self.ingest()
        inserts=[sql for sql,_ in self.cur.calls if sql.startswith('INSERT INTO nexus_family_pilot_bookings')]
        self.assertEqual(len(inserts),1)
        self.assertNotIn('confirmation_event_digest',inserts[0]); self.assertFalse(self.cur.proofs)

    def test_expiry_during_insert_rolls_back_proof_and_reservation(self):
        self.cur.after_insert_delay=TTL
        result=self.ingest(capture_confirmation=True)
        self.assertNotIn('CONFIRMADA',result['reply'])
        self.assertFalse(self.cur.bookings); self.assertFalse(self.cur.proofs)
        self.assertTrue(self.conn.committed)  # stale-offer response can still commit

    def test_event_failure_rolls_back_entire_outer_transaction(self):
        self.cur.fail_event=True
        with self.assertRaises(RuntimeError): self.ingest(capture_confirmation=True)
        self.assertTrue(self.conn.rolled_back); self.assertFalse(self.conn.committed)
        self.assertFalse(self.cur.bookings); self.assertFalse(self.cur.proofs)
        self.assertEqual(self.cur.sessions[self.key]['stage'],'confirm')

    def test_missing_schema_fails_closed_without_legacy_fallback(self):
        self.cur.fail_schema=True
        with self.assertRaises(RuntimeError): self.ingest(capture_confirmation=True)
        self.assertTrue(self.conn.rolled_back); self.assertFalse(self.cur.bookings)
        self.assertFalse(self.cur.proofs); self.assertFalse(self.cur.events)

    def test_direct_call_without_trusted_ingest_context_rejected_before_sql(self):
        for args in ({}, {'_confirmation_event_digest':'bad'},
                     {'_confirmation_event_digest':'a'*64,'enforce_window':False}):
            calls=len(self.cur.calls)
            with self.assertRaises(ValueError):
                p._patient_turn(self.cur,*self.key,'unused',capture_confirmation=True,**args)
            self.assertEqual(len(self.cur.calls),calls)

    def test_nonbool_mode_fails_before_database(self):
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service',
                   side_effect=AssertionError('DB reached')) as connect:
            with self.assertRaises(ValueError):
                p.ingest_pilot_message(self.raw,clinic_id=self.clinic,digest_key=KEY,
                    test_phone_number_id=PHONE,dsn='postgresql://fixture',capture_confirmation=1)
            connect.assert_not_called()

    def test_schema_spec_deferred_tenant_sender_fk_and_no_backfill(self):
        sql=(Path(__file__).parents[1]/'sql/family_confirmation_provenance_v1.sql').read_text()
        self.assertIn('BEGIN;',sql); self.assertTrue(sql.rstrip().endswith('COMMIT;'))
        self.assertIn('FOREIGN KEY(clinic_id,confirmation_event_digest,contact_digest)',sql)
        self.assertIn('REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest)',sql)
        self.assertIn('DEFERRABLE INITIALLY DEFERRED',sql)
        self.assertIn('BEFORE UPDATE ON nexus_family_pilot_bookings',sql)
        self.assertNotIn('UPDATE nexus_family_pilot_bookings SET',sql)
        self.assertNotIn('DELETE FROM',sql)


if __name__=='__main__': unittest.main()
