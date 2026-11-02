"""Offline control-flow/SQL-shape tests; not PostgreSQL lock/concurrency proof."""
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from nexus_adaptacao.calendar_write_candidate import WriteIntent
from nexus_adaptacao.family_calendar_write_pg import BookingBinding,_encode
from nexus_adaptacao.pilot_shared_create_authority_pg import _Scope,SharedCreateRejected
from nexus_adaptacao.pilot_occupancy_evidence_v3 import OccupancyV3
from nexus_adaptacao.pilot_occupancy_projection_v3 import HoldV3,ProjectionV3Rejected

CONTACT='c'*64
EVENT='a'*64
NOW=datetime(2026,11,3,tzinfo=timezone.utc)

class Cursor:
    def __init__(self,rows,consent=True): self.rows=rows;self.consent=consent;self.sql=[]
    def execute(self,sql,args): self.sql.append((sql,args))
    def fetchone(self): return (self.consent,'PAI')
    def fetchall(self): return list(self.rows)

def predecessor():
    binding=BookingBinding(WriteIntent('clinic','calendar','professional','unit','old','old','create',NOW,NOW+timedelta(minutes=30)),
        'slot',CONTACT,EVENT,'b'*64,'revision','availability')
    return ['v1:'+EVENT,EVENT,_encode(binding),'applied','old','applied','professional',EVENT,'cancelled',False,None,1]

def evidence(booking='new',start=NOW):
    return OccupancyV3('clinic','professional','calendar','unit','service',booking,'revision',
        start,start+timedelta(minutes=30),0,0)

class Admission(unittest.TestCase):
    def setUp(self):
        self.config=NS(practitioner=NS(professional_id='professional'))
        self.scope=_Scope(NS(_limit=10,_configs=NS(load_configuration=lambda cur,clinic:self.config)),'clinic',CONTACT)
        self.binding=NS(episode_id='ep2:'+'d'*64,source_event_digest='d'*64)

    def admit(self,rows,holds=()):
        cur=Cursor(rows)
        with patch.object(self.scope,'_configuration',return_value=self.config),patch.object(self.scope,'_holds',return_value=holds) as projection,patch.object(self.scope,'_evidence',return_value=evidence()):
            result=self.scope.admit_episode(cur,self.binding)
        return result,cur,projection

    def test_cancelled_predecessor_admits_without_mutation(self):
        row=predecessor();original=tuple(row)
        result,cur,projection=self.admit([row])
        self.assertTrue(result);self.assertEqual(tuple(row),original);projection.assert_called_once()
        self.assertIn('FOR UPDATE',cur.sql[0][0])
        self.assertIn('LEFT JOIN',cur.sql[1][0]);self.assertIn('j.source_event_digest=b.confirmation_event_digest',cur.sql[1][0])
        self.assertTrue(all(sql.startswith('SELECT') for sql,args in cur.sql))

    def test_first_episode_has_no_predecessor(self): self.assertTrue(self.admit([])[0])

    def test_unknown_incomplete_pending_active_cross_professional_block(self):
        for column,value in ((2,None),(3,'unknown'),(3,'attempted'),(3,'rejected'),(5,None),(5,'unknown'),(6,'other'),(7,'e'*64),(8,'held'),(9,True),(9,None),(10,'pending'),(11,True),(11,0)):
            with self.subTest(column=column,value=value):
                row=predecessor();row[column]=value
                with self.assertRaises((SharedCreateRejected,ValueError)): self.admit([row])

    def test_duplicate_or_old_event_replay_blocks(self):
        row=predecessor()
        with self.assertRaises(SharedCreateRejected): self.admit([row,row])
        self.binding.source_event_digest=EVENT
        with self.assertRaises(SharedCreateRejected): self.admit([row])

    def test_cancelled_flags_without_projection_proof_block(self):
        with patch.object(self.scope,'_configuration',return_value=self.config),patch.object(self.scope,'_holds',side_effect=ProjectionV3Rejected('fixture')):
            with self.assertRaises(ProjectionV3Rejected):self.scope.admit_episode(Cursor([predecessor()]),self.binding)

    def test_remaining_predecessor_hold_blocks_even_nonoverlapping(self):
        hold=HoldV3('create','1',evidence('old',NOW+timedelta(days=1)))
        with self.assertRaises(SharedCreateRejected):self.admit([predecessor()],(hold,))

    def test_overlapping_alias_is_blocked_by_common_projection(self):
        hold=HoldV3('create','1',evidence('unrelated',NOW+timedelta(minutes=15)))
        with self.assertRaises(SharedCreateRejected):self.admit([predecessor()],(hold,))

    def test_restart_requires_actual_history_and_release(self):
        with patch.object(self.scope,'begin'),patch.object(self.scope,'_holds',return_value=()):
            with self.assertRaises(SharedCreateRejected):self.scope.require_released_predecessors(Cursor([]))
            self.assertTrue(self.scope.require_released_predecessors(Cursor([predecessor()])))
            with self.assertRaises(SharedCreateRejected):self.scope.require_released_predecessors(Cursor([predecessor()],consent=False))

    def test_bounded_history_fails_closed(self):
        self.scope.host._limit=0
        with self.assertRaises(SharedCreateRejected):self.admit([predecessor()])

class ProjectionIntegration(unittest.TestCase):
    """Run actual terminal projector and admission on one scripted cursor."""
    def setUp(self):
        import test_pilot_first_cancel_projection as cancelled
        import test_pilot_occupancy_projection_v3 as projection_fixture
        self.fixture=cancelled.FirstCancelTests();self.fixture.setUp()
        self.f=self.fixture.f
        # Fixture's origin is a genuine canonical cancelled CREATE. Adapt only
        # identity fields, rebuilding its canonical reference consistently.
        import json,hashlib
        from nexus_adaptacao import google_create_origin_release as origin
        row=self.f.creates[0]
        command=json.loads(row['confirmation_json'])
        command['patient_ref']=CONTACT;command['confirmation_ref']=EVENT
        row['confirmation_json']=json.dumps(command,sort_keys=True,separators=(',', ':'));row['confirmation_ref']=EVENT
        ref=json.loads(self.f.books[0]['origin_claim_reference'])
        ref['confirmation_ref']=EVENT
        ref['confirmation_sha256']=hashlib.sha256(row['confirmation_json'].encode()).hexdigest()
        self.f.books[0]['origin_claim_reference']=json.dumps(ref,sort_keys=True,separators=(',', ':'))
        a=self.f.a
        old=BookingBinding(WriteIntent(a.clinic,a.calendar,a.professional,a.unit,a.booking,'op','create',a.start,a.end),
            'slot',CONTACT,EVENT,'b'*64,'rev','availability')
        self.row=['v1:'+EVENT,EVENT,_encode(old),'applied',a.booking,'applied',a.professional,EVENT,'cancelled',False,None,1]
        class IntegratedCursor(projection_fixture.Cursor):
            def execute(inner,sql,args=()):
                if sql.startswith('SELECT consent_confirmed,role'):
                    inner.result=(True,'PAI')
                elif 'FROM nexus_family_pilot_bookings b' in sql:
                    inner.rows=[self.row]
                else:super().execute(sql,args)
            def fetchall(inner):return list(inner.rows)
        self.cur=IntegratedCursor(self.f)
        self.config=NS(practitioner=NS(professional_id='professional'))
        self.scope=_Scope(NS(_limit=10),'clinic',CONTACT)
        self.binding=NS(episode_id='ep2:'+'d'*64,source_event_digest='d'*64)

    def run_admission(self):
        with patch.object(self.scope,'_configuration',return_value=self.config),patch.object(self.scope,'_evidence',return_value=replace(self.f.a,booking='new')):
            return self.scope.admit_episode(self.cur,self.binding)

    def test_complete_cancellation_lineage_admits(self):
        self.assertTrue(self.run_admission());self.assertTrue(self.cur.locked)

    def test_missing_applied_receipt_blocks_even_terminal_flags(self):
        self.f.events=[]
        with self.assertRaises(ProjectionV3Rejected):self.run_admission()

class SerializedContenders(unittest.TestCase):
    """Python lock simulation only; not evidence of PostgreSQL concurrency."""
    def contend(self,same_patient):
        import threading,hashlib,json
        from nexus_adaptacao.family_calendar_write_pg import finalize_episode
        lock=threading.RLock();barrier=threading.Barrier(2)
        rows={};holds=[];outcomes=[];errors=[]
        config=NS(clinic_id='clinic',calendar_id='calendar',unit_id='unit',revision='revision',
            practitioner=NS(professional_id='professional'),service=NS(service_id='service',duration_minutes=30,buffer_before_minutes=0,buffer_after_minutes=0),
            slots=(NS(slot_id='alias-a',start=NOW),NS(slot_id='alias-b',start=NOW+timedelta(minutes=60 if same_patient else 15))))
        def worker(index):
            contact=CONTACT if same_patient else str(index+1)*64
            slot=config.slots[index]
            legacy=hashlib.sha256(json.dumps(['clinic',contact,'revision',slot.slot_id],sort_keys=True,separators=(',',':')).encode()).hexdigest()
            template=BookingBinding(WriteIntent('clinic','calendar','professional','unit',legacy,legacy,'create',slot.start,slot.start+timedelta(minutes=30)),
                slot.slot_id,contact,'0'*64,'0'*64,'revision','availability')
            binding=finalize_episode(template,event_digest=str(index+3)*64,offer_sha256='f'*64)
            scope=_Scope(NS(_limit=10,_configs=NS(load_configuration=lambda cur,clinic:config)),'clinic',contact)
            try:
                barrier.wait(timeout=5)
                # Stand-in for the common xact lock, held until fake insert.
                with lock,patch.object(scope,'begin'),patch.object(scope,'_holds',side_effect=lambda cur,c:tuple(holds)):
                    cur=Cursor(rows.get(contact,[]))
                    try:scope.admit_episode(cur,binding)
                    except SharedCreateRejected:outcomes.append('blocked');return
                    rows.setdefault(contact,[]).append([binding.episode_id,binding.source_event_digest,_encode(binding),
                        'staged',binding.intent.booking_id,'confirmed','professional',binding.source_event_digest,'held',None,None,None])
                    holds.append(HoldV3('create','1',scope._evidence(config,binding)))
                    outcomes.append('winner')
            except Exception as error:errors.append(error)
        threads=[threading.Thread(target=worker,args=(index,)) for index in range(2)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads));self.assertEqual(errors,[])
        self.assertCountEqual(outcomes,['winner','blocked']);self.assertEqual(sum(map(len,rows.values())),1)

    def test_distinct_events_same_patient_different_slots_one_winner(self):self.contend(True)
    def test_distinct_patients_overlapping_aliases_one_winner(self):self.contend(False)

class PrepareDefense(unittest.TestCase):
    def setUp(self):
        from nexus_adaptacao.family_calendar_write_pg import finalize_episode,_canonical
        import hashlib
        identity=hashlib.sha256(_canonical(['clinic',CONTACT,'revision','slot']).encode()).hexdigest()
        template=BookingBinding(WriteIntent('clinic','calendar','professional','unit',identity,identity,'create',NOW,NOW+timedelta(minutes=30)),
            'slot',CONTACT,'0'*64,'0'*64,'revision','availability')
        self.binding=finalize_episode(template,event_digest='d'*64,offer_sha256='e'*64)
        self.own=[self.binding.episode_id,self.binding.source_event_digest]+[None]*10
        self.config=NS(practitioner=NS(professional_id='professional'))
        self.scope=_Scope(NS(_limit=10),'clinic',CONTACT)

    def check(self,rows):
        with patch.object(self.scope,'_holds',return_value=()):
            return self.scope._released_predecessors(Cursor(rows),self.config,require_history=True,exclude_verified=self.binding)

    def test_exact_unstaged_source_only_can_be_excluded(self):
        self.assertEqual(self.check([predecessor(),self.own]),())
        for rows in ([predecessor()], [self.own,self.own], [['foreign',*self.own[1:]]], [[self.own[0],EVENT,*self.own[2:]]]):
            with self.subTest(rows=rows),self.assertRaises(SharedCreateRejected):self.check(rows)

    def test_existing_own_journal_requires_same_bytes_and_booking(self):
        row=list(self.own);row[2]=_encode(self.binding);row[3]='staged';row[4]=self.binding.intent.booking_id
        self.assertEqual(self.check([row]),())
        for column,value in ((2,_encode(replace(self.binding,availability_ref='foreign'))),(4,'foreign')):
            changed=list(row);changed[column]=value
            with self.subTest(column=column),self.assertRaises(SharedCreateRejected):self.check([changed])
        incomplete=list(self.own);incomplete[3]='staged'
        with self.assertRaises(SharedCreateRejected):self.check([incomplete])

    def test_prepare_rechecks_before_record_or_insert(self):
        old=predecessor();old[3]='unknown'
        with patch.object(self.scope,'_configuration',return_value=self.config),patch.object(self.scope,'_source') as source,patch.object(self.scope,'_record') as record,patch.object(self.scope,'_holds',return_value=()):
            with self.assertRaises(SharedCreateRejected):self.scope.prepare(Cursor([old,self.own]),self.binding)
            source.assert_called_once();record.assert_not_called()

    def test_prepare_verifies_source_before_exclusion(self):
        order=[]
        class ReachedRecord(Exception):pass
        with patch.object(self.scope,'_configuration',return_value=self.config),patch.object(self.scope,'_source',side_effect=lambda *args:order.append('source')),patch.object(self.scope,'_holds',side_effect=lambda *args:order.append('projection') or ()),patch.object(self.scope,'_record',side_effect=ReachedRecord):
            with self.assertRaises(ReachedRecord):self.scope.prepare(Cursor([predecessor(),self.own]),self.binding)
        self.assertEqual(order,['source','projection'])

if __name__=='__main__':unittest.main()
