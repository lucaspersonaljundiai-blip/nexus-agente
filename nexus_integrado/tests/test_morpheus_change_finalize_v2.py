"""Scripted DBAPI state transitions, not PostgreSQL/Google or authority evidence."""
from copy import deepcopy
from contextlib import contextmanager
from dataclasses import fields, replace
import re
import unittest
from unittest.mock import patch

import test_google_create_origin_release as fixture
import morpheus_change_finalize_v2 as m
from morpheus_change_evidence import ChangeEvidenceV2, OccupancyEvidenceV2


class Cursor(fixture.Cursor):
    """Execute the small DML subset against mutable records with exact row CAS."""
    def __init__(self, original):
        super().__init__(original.origin, original.op, None, original.booking)
        self.fail = None

    def execute(self, sql, params=()):
        mutation = re.match(r'UPDATE morpheus_changes_v1\.(operations|bookings) SET (.+?) WHERE', sql)
        if mutation:
            self.calls.append((sql, params)); self.result = None
            table, assignments = mutation.groups()
            columns = re.search(r'AND ROW\((.+?)\) IS NOT DISTINCT', sql).group(1).split(',')
            names = [part.split('=')[0] for part in assignments.split(',')]
            row = self.op if table == 'operations' else self.booking
            values, identity, expected = params[:len(names)], params[len(names):len(names)+2], params[len(names)+2:]
            assert identity == ('clinic', 'change-operation' if table == 'operations' else 'booking')
            if self.fail == table or tuple(row[k] for k in columns) != expected:
                return
            row.update(zip(names, values))
            self.result = (row['state' if table == 'operations' else 'revision'],)
        elif sql.startswith('INSERT INTO morpheus_changes_v1.applied_events'):
            self.calls.append((sql, params)); self.result = None
            if self.fail == 'event' or self.event is not None:
                raise RuntimeError('synthetic unique event failure')
            self.event = dict(zip(('clinic','operation_id',*m.origin_hook._EVENT_COLUMNS), params))
            self.result = (self.event['revision'],)
        elif sql.startswith('SELECT ') and 'FROM morpheus_changes_v1.operations' in sql:
            self.calls.append((sql, params))
            names = sql.split(' FROM')[0][7:].split(',')
            self.result = tuple(self.op[k] for k in names)
        else:
            super().execute(sql, params)


class FinalizeTests(unittest.TestCase):
    def setUp(self):
        self.seed = fixture.OriginTests()
        self.seed.setUp()
        self.addCleanup(self.seed.doCleanups)
        self.origin = self.seed.ref
        c = self.seed.cursor
        self.source = OccupancyEvidenceV2(*m.origin_hook._source_values(self.origin), 'd'*64)
        self.target = OccupancyEvidenceV2(*(c.op[k] for k in m.origin_hook._TARGET), 'e'*64)
        self.evidence = ChangeEvidenceV2('reschedule',0,self.source,self.target,
                                       'change-confirmation','a'*64,'f'*64)
        c.op.update(state='claimed',fingerprint='2'*64)
        c.booking.update(**{f.name:getattr(self.source,f.name) for f in fields(self.source)},
                         revision=0,pending='change-operation',etag='"old"',active=True)
        self.c = Cursor(c)
        self.kw = dict(origin=self.origin,operation_id='change-operation',fingerprint='2'*64,
                       expected_etag='"old"',resulting_etag='"etag"',evidence=self.evidence,enabled=True)

    def run_stage(self):
        return m.stage_first_applied_change_in_transaction(self.c, **self.kw)

    def denied(self):
        with self.assertRaisesRegex(m.ChangeFinalizationRejected,
                                    '^Change finalization unavailable; roll back transaction$'):
            self.run_stage()

    def snapshot(self):
        return deepcopy((self.c.origin,self.c.op,self.c.event,self.c.booking))

    @contextmanager
    def caller_transaction(self, *, lose_ack=False):
        before = self.snapshot()
        try:
            yield
        except Exception:
            self.c.origin,self.c.op,self.c.event,self.c.booking = before
            raise
        # Only this synthetic owner manages durability, never the finalizer.
        if lose_ack:
            raise ConnectionError('commit applied but acknowledgement lost')

    def test_reschedule_stages_all_four_records_with_original_hook(self):
        original_create = deepcopy(self.c.origin)
        result = self.run_stage()
        self.assertEqual(m.StagedFirstChange('change-operation',1),result)
        self.assertEqual('applied',self.c.op['state'])
        self.assertEqual('superseded',self.c.origin['occupancy_state'])
        self.assertEqual(2,self.c.origin['occupancy_revision'])
        self.assertEqual('e'*64,self.c.booking['occupancy_digest'])
        self.assertEqual('d'*64,self.c.event['source_occupancy_digest'])
        self.assertEqual('e'*64,self.c.event['result_occupancy_digest'])
        self.assertEqual('"etag"',self.c.booking['etag'])
        self.assertIsNone(self.c.booking['pending'])
        self.assertEqual(1,self.c.booking['revision'])
        for k in original_create:
            if k not in ('occupancy_state','occupancy_revision','occupancy_release_json'):
                self.assertEqual(original_create[k],self.c.origin[k])
        self.assertFalse(hasattr(result,'durable'))
        self.assertFalse(hasattr(result,'may_notify'))

    def test_cancel_keeps_source_audit_and_nulls_only_result_evidence(self):
        self.kw.update(evidence=replace(self.evidence,operation='cancel',target=None),resulting_etag=None)
        self.c.op.update(self.kw['evidence'].operation_columns())
        self.run_stage()
        self.assertFalse(self.c.booking['active'])
        self.assertEqual('cancelled',self.c.origin['occupancy_state'])
        self.assertEqual(self.source.starts,self.c.booking['starts'])
        self.assertEqual('d'*64,self.c.booking['occupancy_digest'])
        self.assertEqual('"old"',self.c.booking['etag'])
        self.assertIsNone(self.c.event['result_occupancy_digest'])
        self.assertIsNone(self.c.event['resulting_etag'])

    def test_common_lock_precedes_every_row_lock_and_all_dml(self):
        self.run_stage()
        self.assertEqual('SHOW transaction_isolation',self.c.calls[0][0])
        self.assertEqual((m.SHARED_OCCUPANCY_LOCK_SQL,
            (m.occupancy_lock_key('clinic','professional'),)),self.c.calls[1])
        self.assertTrue(all('FOR UPDATE' not in s and not s.startswith(('INSERT','UPDATE'))
                            for s,_ in self.c.calls[:2]))
        self.assertFalse(any(s.startswith(('COMMIT','ROLLBACK','SAVEPOINT','DELETE')) for s,_ in self.c.calls))
        self.assertEqual(2,sum(s==m.SHARED_OCCUPANCY_LOCK_SQL for s,_ in self.c.calls))

    def test_default_off_and_non_boolean_enable_no_sql(self):
        for enabled in (False,None,1,'true'):
            self.kw['enabled']=enabled;self.denied()
        del self.kw['enabled'];self.denied()
        self.assertEqual([],self.c.calls)

    def test_autocommit_or_wrong_isolation_denied_before_locks(self):
        self.c.connection.autocommit=True;self.denied();self.assertEqual([],self.c.calls)
        self.c.connection.autocommit=False;self.c.isolation='repeatable read';self.denied()
        self.assertEqual([('SHOW transaction_isolation',())],self.c.calls)

    def test_every_persisted_source_and_intent_field_is_bound(self):
        for row,changes in ((self.c.booking, {'revision':1,'pending':'other','active':False,
                'occupancy_version':None,'etag':'"other"','calendar':'other','professional':'other',
                'unit':'other','event':'other','origin_claim_reference':'{}','occupancy_digest':'0'*64,
                'buffer_before_seconds':61}), (self.c.op, {'fingerprint':'0'*64,'booking':'other',
                'confirmation_digest':'0'*64,'confirmation_reference':'other','source_booking_revision':1,
                'source_occupancy_digest':'c'*64,'target_occupancy_digest':'0'*64,
                'target_buffer_after_seconds':181,'state':'applied','occupancy_version':1})):
            for key,value in changes.items():
                with self.subTest(key=key):
                    old=row[key];row[key]=value
                    self.denied();row[key]=old
        self.assertFalse(any(s.startswith(('UPDATE','INSERT')) for s,_ in self.c.calls))

    def test_unknown_claim_can_finish_only_through_applied_entrypoint(self):
        self.c.op['state']='unknown';self.run_stage()
        self.assertEqual('applied',self.c.op['state'])
        self.assertEqual(1,self.c.event['revision'])

    def test_unsupported_later_revision_and_malformed_etags_fail_before_sql(self):
        original=dict(self.kw)
        for updates in ({'evidence':replace(self.evidence,source_booking_revision=1)},
                        {'resulting_etag':None},{'resulting_etag':'W/"weak"'},
                        {'expected_etag':'invalid'},{'fingerprint':'bad'},
                        {'origin':replace(self.origin,calendar_id='primary')}):
            self.kw=original|updates;self.denied()
        self.assertEqual([],self.c.calls)

    def test_complete_raw_source_must_match_origin_even_with_same_digest(self):
        self.kw['evidence']=replace(self.evidence,source=replace(self.source,buffer_after_seconds=121))
        self.denied();self.assertEqual([],self.c.calls)

    def test_operation_cas_miss_never_mutates_booking_or_event(self):
        self.c.fail='operations';before=self.snapshot();self.denied()
        self.assertEqual(before,self.snapshot())

    def test_booking_cas_failure_rolls_back_staged_operation(self):
        self.c.fail='bookings';before=self.snapshot()
        with self.assertRaises(m.ChangeFinalizationRejected):
            with self.caller_transaction():self.run_stage()
        self.assertEqual(before,self.snapshot())

    def test_event_insert_failure_rolls_back_operation_and_booking(self):
        self.c.fail='event';before=self.snapshot()
        with self.assertRaises(m.ChangeFinalizationRejected):
            with self.caller_transaction():self.run_stage()
        self.assertEqual(before,self.snapshot())

    def test_original_hook_cas_failure_rolls_back_all_change_writes(self):
        self.c.cas_miss=True;before=self.snapshot()
        with self.assertRaises(m.ChangeFinalizationRejected):
            with self.caller_transaction():self.run_stage()
        self.assertEqual(before,self.snapshot())
        self.assertTrue(any(s.startswith('INSERT') for s,_ in self.c.calls))

    def test_mismatched_create_fence_cannot_escape_with_applied_booking(self):
        self.c.origin['execution_fence']=4;before=self.snapshot()
        with self.assertRaises(m.ChangeFinalizationRejected):
            with self.caller_transaction():self.run_stage()
        self.assertEqual(before,self.snapshot())

    def test_replay_rejected_without_second_event_or_second_revision(self):
        self.run_stage();before=self.snapshot();calls=len(self.c.calls)
        self.denied();self.assertEqual(before,self.snapshot())
        self.assertFalse(any(s.startswith(('UPDATE','INSERT')) for s,_ in self.c.calls[calls:]))

    def test_lost_commit_ack_does_not_make_replaying_finalizer_safe(self):
        with self.assertRaises(ConnectionError):
            with self.caller_transaction(lose_ack=True):self.run_stage()
        before=self.snapshot();self.denied();self.assertEqual(before,self.snapshot())
        self.assertEqual(1,self.c.event['revision'])

    def test_duplicate_event_rejected_and_rolled_back_not_suppressed(self):
        self.c.event={'sentinel':'preexisting'};before=self.snapshot()
        with self.assertRaises(m.ChangeFinalizationRejected):
            with self.caller_transaction():self.run_stage()
        self.assertEqual(before,self.snapshot())


if __name__=='__main__':unittest.main()
