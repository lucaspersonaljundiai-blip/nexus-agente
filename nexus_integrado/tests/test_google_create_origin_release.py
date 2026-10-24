"""Synthetic cursor-only contract tests, NOT PostgreSQL concurrency/authority."""
from dataclasses import replace
from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
import hashlib
import json
import unittest
from zoneinfo import ZoneInfo
from unittest.mock import patch
from nexus_adaptacao import google_create_origin_release as m


class Cursor:
    def __init__(self,origin,op,event,booking):
        self.connection=SimpleNamespace(autocommit=False)
        self.origin=origin;self.op=op;self.event=event;self.booking=booking
        self.calls=[];self.result=None;self.cas_miss=False;self.isolation='read committed'
    def execute(self,sql,params=()):
        self.calls.append((sql,params));self.result=None
        if sql=='SHOW transaction_isolation':self.result=(self.isolation,)
        elif sql==m.SHARED_OCCUPANCY_LOCK_SQL:pass
        elif 'FROM trinity_test_booking_claim' in sql:self.result=tuple(self.origin[k] for k in m._ORIGIN_COLUMNS)
        elif 'FROM morpheus_changes_v1.operations' in sql:self.result=tuple(self.op[k] for k in m._OP_COLUMNS)
        elif 'FROM morpheus_changes_v1.applied_events' in sql:self.result=tuple(self.event[k] for k in m._EVENT_COLUMNS)
        elif 'FROM morpheus_changes_v1.bookings' in sql:
            if self.booking is None:raise AssertionError('Historical replay must not read current booking')
            self.result=tuple(self.booking[k] for k in m._BOOK_COLUMNS)
        elif sql.startswith('UPDATE trinity_test_booking_claim'):
            if self.cas_miss:return
            state,receipt,clinic,booking,*expected=params
            assert tuple(expected)==tuple(self.origin[k] for k in m._ORIGIN_COLUMNS)
            self.origin.update(occupancy_state=state,occupancy_release_json=receipt,
                               occupancy_revision=self.origin['occupancy_revision']+1)
            self.result=(self.origin['occupancy_revision'],)
        else:raise AssertionError(sql)
    def fetchone(self):return self.result


class OriginTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket',side_effect=AssertionError('No network')).start()
        self.now=datetime(2026,10,24,12,tzinfo=timezone.utc)
        cmd=dict(operator_id='operator',patient_ref='patient',google_account='account',service_id='service',
            slot_id='slot',time_zone='UTC',schedule_version='schedule',confirmation_ref='confirmation',
            idempotency_key='idempotency',clinic_id='clinic',calendar_id='calendar',professional_id='professional',
            unit_id='unit',booking_id='booking',operation_id='create-operation',operation='create',
            start=m._instant(self.now),end=m._instant(self.now+timedelta(hours=1)),expected_etag=None,schema_version=2)
        canonical=json.dumps(cmd,sort_keys=True,separators=(',',':'),ensure_ascii=True)
        self.ref=m.CreateOriginClaimReferenceV1('clinic','booking','confirmation',
            hashlib.sha256(canonical.encode()).hexdigest(),'execution',3,1,'calendar','professional','unit',
            'service','event',self.now,self.now+timedelta(hours=1),60,120,'buffer-policy','b'*64,'c'*64)
        self.release=m.CreateOriginReleaseV1('change-operation',0,1,'d'*64,'e'*64,'f'*64,'event','"etag"','rescheduled')
        row=dict(schema_version=2,confirmation_json=canonical,confirmation_ref='confirmation',professional_id='professional',
            starts_at=self.ref.starts_at,ends_at=self.ref.ends_at,buffer_before_seconds=60,buffer_after_seconds=120,
            execution_id='execution',execution_fence=3,policy_version='access-policy',execution_expires_at=self.now,
            state='applied',event_id='event',slot_key='idempotency',occupancy_version=2,occupancy_revision=1,
            occupancy_state='held',buffer_policy_revision='buffer-policy',buffer_policy_digest='b'*64,
            occupancy_digest='c'*64,occupancy_release_json=None)
        op=dict(booking='booking',calendar='calendar',professional='professional',unit='unit',operation='reschedule',
            state='applied',occupancy_version=2,source_booking_revision=0,source_occupancy_digest='d'*64,
            occupancy_fingerprint='f'*64,confirmation_reference='change-confirmation',confirmation_digest='a'*64,
            **dict(zip(m._SOURCE,m._source_values(self.ref))),starts=self.now+timedelta(days=1),
            ends=self.now+timedelta(days=1,hours=1),target_service_id='new-service',target_buffer_before_seconds=30,
            target_buffer_after_seconds=180,target_buffer_policy_revision='new-policy',target_buffer_policy_digest='1'*64,
            target_occupancy_digest='e'*64)
        event=dict(booking='booking',revision=1,event='event',resulting_etag='"etag"',source_booking_revision=0,
            source_occupancy_digest='d'*64,result_occupancy_digest='e'*64,occupancy_fingerprint='f'*64)
        booking=dict(calendar='calendar',professional='professional',unit='unit',event='event',
            starts=op['starts'],ends=op['ends'],etag='"etag"',active=True,pending=None,revision=1,occupancy_version=2,
            service_id='new-service',buffer_before_seconds=30,buffer_after_seconds=180,buffer_policy_revision='new-policy',
            buffer_policy_digest='1'*64,occupancy_digest='e'*64,origin_claim_reference=m.canonical_origin_reference(self.ref))
        self.cursor=Cursor(row,op,event,booking)
    def run_hook(self):return m.release_create_origin_hold_in_transaction(self.cursor,origin=self.ref,release=self.release)
    def denied(self):
        with self.assertRaisesRegex(m.OriginReleaseRejected,'^CREATE origin release unavailable; roll back transaction$'):
            self.run_hook()
    def test_first_handoff_exact_cas_preserves_audit_and_separate_postlock_reads(self):
        original=dict(self.cursor.origin);result=self.run_hook()
        self.assertEqual(m.OriginReleaseResult(True,2),result)
        self.assertEqual('superseded',self.cursor.origin['occupancy_state'])
        for k,v in original.items():
            if k not in ('occupancy_state','occupancy_revision','occupancy_release_json'):self.assertEqual(v,self.cursor.origin[k])
        self.assertEqual(m.SHARED_OCCUPANCY_LOCK_SQL,self.cursor.calls[1][0])
        self.assertTrue(self.cursor.calls[2][0].startswith('SELECT '))
        self.assertEqual((m.occupancy_lock_key('clinic','professional'),),self.cursor.calls[1][1])
        self.assertIn('IS NOT DISTINCT FROM ROW',self.cursor.calls[-1][0])
    def test_cancel_null_result_keeps_inactive_source_audit(self):
        self.release=replace(self.release,outcome='cancelled',result_occupancy_digest=None,resulting_etag=None)
        self.cursor.op.update(operation='cancel',starts=self.ref.starts_at,ends=self.ref.ends_at,target_occupancy_digest=None)
        for k in m._TARGET[2:]:self.cursor.op[k]=None
        self.cursor.event.update(result_occupancy_digest=None,resulting_etag=None)
        self.cursor.booking.update(active=False,occupancy_digest='d'*64,
            **dict(zip(('starts','ends','service_id','buffer_before_seconds','buffer_after_seconds',
                'buffer_policy_revision','buffer_policy_digest'),m._source_values(self.ref))))
        self.assertEqual(m.OriginReleaseResult(True,2),self.run_hook())
        self.assertEqual('cancelled',self.cursor.origin['occupancy_state'])
    def test_replay_after_later_booking_changes_uses_immutable_first_event_only(self):
        self.run_hook();self.cursor.booking=None;before=len(self.cursor.calls)
        self.assertEqual(m.OriginReleaseResult(False,2),self.run_hook())
        self.assertFalse(any(sql.startswith('UPDATE') for sql,_ in self.cursor.calls[before:]))
        self.cursor.event['occupancy_fingerprint']='0'*64;self.denied()
    def test_replay_different_release_does_not_increment(self):
        self.run_hook();self.release=replace(self.release,operation_id='later-operation')
        self.denied();self.assertEqual(2,self.cursor.origin['occupancy_revision'])
    def test_missing_legacy_unknown_wrong_fence_and_false_integer_fail_closed(self):
        original=dict(self.cursor.origin)
        for changes in ({'schema_version':None},{'occupancy_version':None},{'state':'unknown'},
                        {'execution_fence':4},{'buffer_before_seconds':True},{'occupancy_revision':True},
                        {'occupancy_digest':'0'*64}):
            self.cursor.origin=original|changes;self.denied()
        self.assertFalse(any(sql.startswith('UPDATE') for sql,_ in self.cursor.calls))
    def test_full_source_target_policy_and_current_booking_mismatches_rejected(self):
        for obj,key,value in ((self.cursor.op,'source_buffer_before_seconds',0),
                (self.cursor.op,'source_buffer_policy_digest','0'*64),
                (self.cursor.booking,'buffer_after_seconds',0),
                (self.cursor.booking,'origin_claim_reference','{}'),
                (self.cursor.booking,'revision',2),(self.cursor.booking,'pending','other'),
                (self.cursor.event,'source_booking_revision',1)):
            old=obj[key];obj[key]=value;self.denied();obj[key]=old
    def test_invalid_result_nullability_unknown_and_missing_confirmation_provenance(self):
        original=self.release
        for changes in ({'outcome':'unknown'},{'outcome':'cancelled'},
                        {'resulting_etag':None},{'result_occupancy_digest':None}):
            self.release=replace(original,**changes);self.denied()
        self.release=original;self.cursor.op['confirmation_reference']=None;self.denied()
    def test_transaction_and_cas_failure_never_manages_callers_transaction(self):
        self.cursor.connection.autocommit=True;self.denied();self.assertEqual([],self.cursor.calls)
        self.cursor.connection.autocommit=False;self.cursor.isolation='repeatable read';self.denied()
        self.cursor.isolation='read committed';self.cursor.cas_miss=True;self.denied()
        self.assertEqual('held',self.cursor.origin['occupancy_state'])
        self.assertFalse(any(sql.startswith(('COMMIT','ROLLBACK','DELETE')) for sql,_ in self.cursor.calls))
    def test_origin_json_canonical_is_exact_and_no_digest_is_minted(self):
        value=m.canonical_origin_reference(self.ref);decoded=json.loads(value)
        self.assertEqual('2026-10-24T12:00:00.000000+00:00',decoded['starts_at'])
        self.assertEqual('c'*64,decoded['occupancy_digest'])
        self.assertNotEqual(self.ref.occupancy_digest,self.release.source_occupancy_digest)
        self.assertNotIn(' ',value);self.assertEqual(value,json.dumps(decoded,sort_keys=True,separators=(',',':')))

    def test_physical_interval_bound_not_dst_wall_clock_duration(self):
        start=datetime(2026,11,1,0,tzinfo=ZoneInfo('America/New_York'))
        end=datetime(2026,11,2,0,tzinfo=ZoneInfo('America/New_York'))
        self.ref=replace(self.ref,starts_at=start,ends_at=end)
        self.denied();self.assertEqual([],self.cursor.calls)

    def test_hook_error_propagates_to_callers_rollback_boundary(self):
        cursor=self.cursor;before=deepcopy((cursor.origin,cursor.op,cursor.event,cursor.booking))
        outcomes=[]
        @contextmanager
        def caller_transaction():
            try:
                yield
                outcomes.append('commit')
            except Exception:
                cursor.origin,cursor.op,cursor.event,cursor.booking=deepcopy(before)
                outcomes.append('rollback')
                raise
        with self.assertRaises(m.OriginReleaseRejected):
            with caller_transaction():
                # Synthetic provisional writes owned by ChangeStore, not hook.
                cursor.booking['revision']=9
                cursor.event['revision']=9
                self.run_hook()
        self.assertEqual(['rollback'],outcomes)
        self.assertEqual(before,(cursor.origin,cursor.op,cursor.event,cursor.booking))
        self.assertFalse(any(sql.startswith(('COMMIT','ROLLBACK')) for sql,_ in cursor.calls))
