"""Scripted DBAPI evidence, no PG/provider or mixed-writer safety proof."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import test_google_create_origin_release as fixture
from nexus_adaptacao import google_shared_occupancy_projection as p
from nexus_adaptacao import google_create_origin_release as v


class Cursor:
    def __init__(self):
        self.connection=SimpleNamespace(autocommit=False);self.calls=[]
        self.creates=[];self.books=[];self.ops=[];self.events=[];self.isolation='read committed'
    def execute(self,sql,params=()):
        self.calls.append((sql,params));self.result=None;self.rows=[]
        if sql=='SHOW transaction_isolation':self.result=(self.isolation,)
        elif sql==p.SHARED_OCCUPANCY_LOCK_SQL:pass
        else:
            if ' FROM trinity_test_booking_claim ' in sql:source,cols=self.creates,p._CREATE
            elif sql.startswith('SELECT '+','.join(p._BOOK)):source,cols=self.books,p._BOOK
            elif sql.startswith('SELECT '+','.join(p._OP)):source,cols=self.ops,p._OP
            elif ' FROM morpheus_changes_v1.applied_events e ' in sql:source,cols=self.events,p._EVENT
            else:raise AssertionError(sql)
            assert sql.endswith(' LIMIT %s')
            self.rows=[tuple(row[k] for k in cols) for row in source][:params[-1]]
    def fetchone(self):return self.result
    def fetchmany(self,limit):return self.rows[:limit]


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.OriginTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.c=Cursor();self.c.creates=[dict(self.f.cursor.origin,booking_id='booking')]
    def read(self,**kwargs):
        return p.read_create_occupancy_in_transaction(self.c,clinic_id='clinic',professional_id='professional',
            **({'enabled':True}|kwargs))
    def denied(self,**kwargs):
        with self.assertRaises(p.OccupancyProjectionRejected):self.read(**kwargs)
    def first_handoff(self):
        self.c.creates[0].update(occupancy_state='superseded',occupancy_revision=2,
            occupancy_release_json=v._canonical(self.f.release))
        self.c.books=[dict(self.f.cursor.booking,booking='booking')]
        self.c.ops=[dict(self.f.cursor.op,operation_id=self.f.release.operation_id)]
        self.c.events=[dict(self.f.cursor.event,operation_id=self.f.release.operation_id)]
    def initial_booking(self):
        book=dict(self.f.cursor.booking,booking='booking',revision=0,occupancy_digest='d'*64,
            **dict(zip(('starts','ends','service_id','buffer_before_seconds','buffer_after_seconds',
                'buffer_policy_revision','buffer_policy_digest'),v._source_values(self.f.ref))))
        self.c.books=[book]
    def test_disabled_no_io_and_isolation_lock_separate_capped_reads(self):
        self.denied(enabled=False);self.assertEqual([],self.c.calls)
        self.read();self.assertEqual(6,len(self.c.calls))
        self.assertEqual(p.SHARED_OCCUPANCY_LOCK_SQL,self.c.calls[1][0])
        self.assertTrue(all(sql.startswith('SELECT ') and sql.endswith(' LIMIT %s') for sql,_ in self.c.calls[2:]))
        self.assertEqual((p.occupancy_lock_key('clinic','professional'),),self.c.calls[1][1])
        self.assertFalse(any(sql.startswith(('UPDATE','DELETE','COMMIT','ROLLBACK')) for sql,_ in self.c.calls))
    def test_all_held_create_states_retain_source_without_ttl_or_booking_exclusion(self):
        for state in ('confirmed','claimed','applied','unknown','conflict','rejected'):
            self.c.creates[0].update(state=state,event_id='event' if state=='applied' else None)
            holds=self.read();self.assertEqual(1,len(holds));self.assertEqual('create',holds[0].lane)
            self.assertEqual(self.f.now-timedelta(seconds=60),holds[0].occupied_start)
        self.c.creates[0]['state']='unexpected';self.denied()
    def test_cap_exceeded_rejects_whole_projection_never_partial(self):
        self.c.creates*=2;self.denied(max_rows=1)
    def test_missing_buffers_legacy_and_broken_canonical_fail_whole_projection(self):
        original=dict(self.c.creates[0])
        for change in ({'schema_version':None},{'buffer_before_seconds':None},
                       {'confirmation_json':'{}'},{'occupancy_digest':None}):
            self.c.creates=[original|change];self.denied()
    def test_terminal_first_receipt_valid_chain_omits_only_create_source(self):
        self.first_handoff()
        with patch.object(v,'release_create_origin_hold_in_transaction',side_effect=AssertionError('Mutator forbidden')):
            holds=self.read()
        self.assertEqual(['booking'],[h.lane for h in holds]);self.assertEqual(self.c.books[0]['starts'],holds[0].starts_at)
        self.c.events[0]['occupancy_fingerprint']='0'*64;self.denied()
    def second_handoff(self,cancel=False):
        self.first_handoff();previous=self.c.ops[0]
        op=deepcopy(previous);op.update(operation_id='second',source_booking_revision=1,
            source_occupancy_digest='e'*64,occupancy_fingerprint='2'*64,
            **dict(zip(v._SOURCE,tuple(previous[k] for k in v._TARGET))))
        event=deepcopy(self.c.events[0]);event.update(operation_id='second',revision=2,
            source_booking_revision=1,source_occupancy_digest='e'*64,occupancy_fingerprint='2'*64)
        if cancel:
            op.update(operation='cancel',starts=self.c.books[0]['starts'],ends=self.c.books[0]['ends'],target_occupancy_digest=None)
            for key in v._TARGET[2:]:op[key]=None
            event.update(result_occupancy_digest=None,resulting_etag=None)
            self.c.books[0].update(active=False,revision=2)
        else:
            op.update(starts=previous['starts']+timedelta(days=1),ends=previous['ends']+timedelta(days=1),target_occupancy_digest='3'*64)
            event.update(result_occupancy_digest='3'*64,resulting_etag='"second"')
            self.c.books[0].update(starts=op['starts'],ends=op['ends'],revision=2,occupancy_digest='3'*64,etag='"second"')
        self.c.ops.append(op);self.c.events.append(event)
    def test_historical_first_receipt_remains_anchor_through_later_revision(self):
        self.second_handoff();self.assertEqual(1,len(self.read()))
        self.c.ops[-1]['source_buffer_after_seconds']=1;self.denied()
    def test_cancelled_chain_no_occupancy_and_reactivation_denied(self):
        self.second_handoff(cancel=True);self.assertEqual((),self.read())
        self.c.books[0]['active']=True;self.denied()
    def test_claimed_unknown_keep_source_and_destination(self):
        self.initial_booking()
        for state in ('claimed','unknown'):
            self.c.ops=[dict(self.f.cursor.op,operation_id='pending',state=state)]
            self.c.books[0]['pending']='pending'
            self.assertEqual({'create','booking','change-source','change-destination'},set(h.lane for h in self.read()))
        self.c.books[0]['pending']=None;self.denied()
    def test_unknown_cancel_retains_source_and_has_no_target(self):
        self.initial_booking();op=dict(self.f.cursor.op,operation_id='pending',state='unknown',operation='cancel',
            starts=self.f.ref.starts_at,ends=self.f.ref.ends_at,target_occupancy_digest=None)
        for key in v._TARGET[2:]:op[key]=None
        self.c.ops=[op];self.c.books[0]['pending']='pending'
        self.assertEqual({'create','booking','change-source'},set(h.lane for h in self.read()))
    def test_conflict_rejected_destinations_conservatively_retained(self):
        self.initial_booking()
        for state in ('conflict','rejected'):
            self.c.ops=[dict(self.f.cursor.op,operation_id='failed',state=state)]
            self.assertEqual({'create','booking','change-destination'},set(h.lane for h in self.read()))
        self.c.ops[0]['state']='unrecognized';self.denied()
    def test_orphan_terminal_pending_and_missing_event_fail_closed(self):
        self.first_handoff();self.c.events=[];self.denied()
        self.first_handoff();self.c.books=[];self.denied()
        self.first_handoff();self.c.ops[0]['booking']='foreign';self.denied()
    def test_revision_gap_or_duplicate_result_never_skipped(self):
        self.second_handoff();self.c.events[-1]['revision']=3;self.denied()
        self.second_handoff();self.c.events[-1]['source_booking_revision']=0;self.denied()

    def test_terminal_receipt_cannot_invent_nonzero_initial_revision(self):
        self.first_handoff()
        receipt=replace(self.f.release,source_booking_revision=5,result_booking_revision=6)
        self.c.creates[0]['occupancy_release_json']=v._canonical(receipt)
        self.c.ops[0]['source_booking_revision']=5
        self.c.events[0].update(source_booking_revision=5,revision=6)
        self.c.books[0]['revision']=6
        self.denied()
