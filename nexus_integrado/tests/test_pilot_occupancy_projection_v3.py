"""Concrete v3 projection against scripted DBAPI records, no real PostgreSQL."""
import hashlib,unittest
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from nexus_adaptacao import google_shared_occupancy_projection as old
from nexus_adaptacao import google_create_origin_release as origin
from nexus_adaptacao.google_confirmed_create_owner_pg import _canonical,ConfirmedCreate
from nexus_adaptacao.calendar_write_candidate import WriteIntent
from nexus_adaptacao.pilot_occupancy_evidence_v3 import OccupancyV3,fingerprint
from nexus_adaptacao.pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction,candidate_conflicts,conflicting_pairs,ProjectionV3Rejected

class Cursor:
    def __init__(self,owner):self.owner=owner;self.connection=SimpleNamespace(autocommit=False);self.result=None;self.rows=[];self.locked=False
    def execute(self,sql,args=()):
        if sql=='SHOW transaction_isolation':self.result=('read committed',)
        elif 'pg_advisory_xact_lock' in sql:self.locked=True
        else:
            if not self.locked:raise AssertionError('projection before lock')
            if 'FROM morpheus_changes_v1.applied_events' in sql:src,columns=self.owner.events,old._EVENT
            elif 'FROM trinity_test_booking_claim' in sql:src,columns=self.owner.creates,old._CREATE
            elif 'FROM morpheus_changes_v1.bookings' in sql:src,columns=self.owner.books,old._BOOK
            elif 'FROM morpheus_changes_v1.operations' in sql:src,columns=self.owner.ops,old._OP
            else:raise AssertionError(sql)
            self.rows=[tuple(r[k] for k in columns) for r in src]
    def fetchone(self):return self.result
    def fetchmany(self,n):return self.rows[:n]

class Tests(unittest.TestCase):
    def setUp(self):
        s=datetime(2026,1,1,12,tzinfo=timezone.utc)
        self.a=OccupancyV3('clinic','professional','cal','unit','service','booking','rev',s,s+timedelta(minutes=30),300,600)
        a=self.a;i=WriteIntent(a.clinic,a.calendar,a.professional,a.unit,a.booking,'op','create',a.start,a.end)
        command=ConfirmedCreate(i,'operator','patient','subject',a.service,'slot','UTC','rev','confirm','key')
        canonical=_canonical(command)
        row=dict(booking_id=a.booking,schema_version=2,confirmation_json=canonical,confirmation_ref='confirm',professional_id=a.professional,
            starts_at=a.start,ends_at=a.end,buffer_before_seconds=a.before,buffer_after_seconds=a.after,execution_id='execution',execution_fence=1,
            policy_version='policy',execution_expires_at=s+timedelta(days=2),state='applied',event_id='event',slot_key='key',
            occupancy_version=3,occupancy_revision=1,occupancy_state='held',buffer_policy_revision=a.policy_revision,
            buffer_policy_digest=a.buffer_digest(),occupancy_digest=a.occupancy_digest(),occupancy_release_json=None)
        self.creates=[row]
        ref=origin.CreateOriginClaimReferenceV1('clinic','booking','confirm',hashlib.sha256(canonical.encode()).hexdigest(),
            'execution',1,1,'cal','professional','unit','service','event',a.start,a.end,a.before,a.after,'rev',a.buffer_digest(),a.occupancy_digest(),occupancy_version=3)
        self.books=[dict(booking='booking',calendar='cal',professional='professional',unit='unit',event='event',starts=a.start,ends=a.end,
            etag='"etag"',active=True,pending='change',revision=0,occupancy_version=3,service_id='service',buffer_before_seconds=a.before,
            buffer_after_seconds=a.after,buffer_policy_revision='rev',buffer_policy_digest=a.buffer_digest(),occupancy_digest=a.occupancy_digest(),
            origin_claim_reference=origin._canonical(ref))]
        b=replace(a,start=a.end+timedelta(hours=1),end=a.end+timedelta(hours=1,minutes=30));self.b=b
        self.ops=[dict(operation_id='change',booking='booking',calendar='cal',professional='professional',unit='unit',operation='reschedule',state='unknown',
            occupancy_version=3,source_booking_revision=0,source_occupancy_digest=a.occupancy_digest(),occupancy_fingerprint=fingerprint('reschedule',a,b,'a'*64),
            confirmation_reference='confirmation',confirmation_digest='a'*64,source_starts=a.start,source_ends=a.end,source_service_id='service',
            source_buffer_before_seconds=a.before,source_buffer_after_seconds=a.after,source_buffer_policy_revision='rev',source_buffer_policy_digest=a.buffer_digest(),
            starts=b.start,ends=b.end,target_service_id='service',target_buffer_before_seconds=b.before,target_buffer_after_seconds=b.after,
            target_buffer_policy_revision='rev',target_buffer_policy_digest=b.buffer_digest(),target_occupancy_digest=b.occupancy_digest())]
        self.events=[]
    def read(self):return read_occupancy_v3_in_transaction(Cursor(self),clinic_id='clinic',professional_id='professional',enabled=True)
    def test_two_sources_unknown_retain_origin_and_target(self):
        h=self.read();self.assertEqual([x.lane for x in h],['create','change-destination'])
        self.assertEqual(h[1].occupancy,self.b);self.assertTrue(candidate_conflicts(replace(self.b,booking='another'),h))
        self.assertEqual(h,self.read())
    def test_buffers_adjacency_and_cross_calendar(self):
        h=self.read();a=self.a
        candidate=replace(a,booking='other',calendar='foreign-cal',unit='foreign-unit',start=a.end+timedelta(minutes=10),end=a.end+timedelta(minutes=40),before=0,after=0)
        self.assertFalse(candidate_conflicts(candidate,h));self.assertTrue(candidate_conflicts(replace(candidate,start=candidate.start-timedelta(seconds=1)),h))
    def test_detects_overlap_between_create_and_change_sources(self):
        b=replace(self.b,start=self.a.end+timedelta(minutes=10),end=self.a.end+timedelta(minutes=40))
        self.ops[0].update(starts=b.start,ends=b.end,target_occupancy_digest=b.occupancy_digest(),
            occupancy_fingerprint=fingerprint('reschedule',self.a,b,'a'*64))
        self.assertEqual(len(conflicting_pairs(self.read())),1)
    def test_version_unknown_changed_evidence_or_terminal_fails(self):
        for table,key,value in ((self.creates,'occupancy_version',2),(self.books,'occupancy_version',None),
                (self.ops,'occupancy_version',2),(self.ops,'target_occupancy_digest','b'*64),(self.ops,'state','applied'),
                (self.creates,'occupancy_state','superseded')):
            r=table[0];previous=r[key];r[key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ProjectionV3Rejected):self.read()
            r[key]=previous
    def test_missing_lock_default_and_foreign_booking_rejected(self):
        with self.assertRaises(ProjectionV3Rejected):read_occupancy_v3_in_transaction(Cursor(self),clinic_id='clinic',professional_id='professional')
        self.ops[0]['booking']='foreign'
        with self.assertRaises(ProjectionV3Rejected):self.read()

if __name__=='__main__':unittest.main()
