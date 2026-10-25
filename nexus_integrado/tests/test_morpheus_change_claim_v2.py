"""Original projection + claim + finalizer, scripted DBAPI only."""
from copy import deepcopy
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
import re
import unittest
import test_google_shared_occupancy_projection as projection_fixture
import test_morpheus_change_finalize_v2 as finish_fixture
import morpheus_change_claim_v2 as m
import morpheus_change_finalize_v2 as finish


class Cursor(finish_fixture.Cursor):
    def __init__(self, original):
        super().__init__(original)
        self.op=None;self.booking['pending']=None
        self.extra_creates=[]
        self.fail_insert=False
    def execute(self,sql,params=()):
        if sql.endswith(' LIMIT %s'):
            reader=projection_fixture.Cursor()
            reader.creates=[dict(self.origin,booking_id='booking'),*self.extra_creates]
            reader.books=[dict(self.booking,booking='booking')]
            reader.ops=[] if self.op is None else [dict(self.op,operation_id='change-operation')]
            reader.events=[] if self.event is None else [dict(self.event,operation_id='change-operation')]
            reader.execute(sql,params);self.rows=reader.rows;self.calls.append((sql,params));self.result=None
        elif sql.startswith('INSERT INTO morpheus_changes_v1.operations'):
            self.calls.append((sql,params))
            if self.fail_insert or self.op is not None:raise RuntimeError('duplicate operation')
            names=re.search(r'operations \((.*?)\)',sql).group(1).split(',')
            self.op=dict(zip(names,params));self.result=(self.op['operation_id'],)
        elif sql.startswith('UPDATE morpheus_changes_v1.bookings SET pending=%s WHERE'):
            self.calls.append((sql,params));self.result=None
            names=re.search(r'AND ROW\((.+?)\) IS NOT DISTINCT',sql).group(1).split(',')
            if self.fail=='bookings' or tuple(self.booking[k] for k in names)!=params[3:]:return
            self.booking['pending']=params[0];self.result=(params[0],)
        else:super().execute(sql,params)
    def fetchmany(self,limit):return self.rows[:limit]


class ClaimTests(unittest.TestCase):
    def setUp(self):
        f=finish_fixture.FinalizeTests();f.setUp();self.addCleanup(f.doCleanups)
        self.c=Cursor(f.c);self.kw={k:v for k,v in f.kw.items() if k!='resulting_etag'}
        self.finish_kw=f.kw
    def claim(self):return m.stage_first_change_claim_in_transaction(self.c,**self.kw)
    def denied(self):
        with self.assertRaises(m.ChangeClaimRejected):self.claim()
    def state(self):return deepcopy((self.c.origin,self.c.booking,self.c.op,self.c.event))
    @contextmanager
    def transaction(self):
        before=self.state()
        try:yield
        except Exception:
            self.c.origin,self.c.booking,self.c.op,self.c.event=before
            raise
    def test_reschedule_persists_full_evidence_then_original_finalizer_applies(self):
        result=self.claim();self.assertEqual(m.StagedFirstClaim('change-operation'),result)
        self.assertFalse(hasattr(result,'durable'))
        self.assertEqual('change-operation',self.c.booking['pending'])
        for key,value in self.kw['evidence'].operation_columns().items():self.assertEqual(value,self.c.op[key])
        finish.stage_first_applied_change_in_transaction(self.c,**self.finish_kw)
        self.assertEqual('superseded',self.c.origin['occupancy_state'])
        self.assertEqual(1,self.c.event['revision'])
    def test_cancel_claim_and_finalization_keeps_audit(self):
        e=replace(self.kw['evidence'],operation='cancel',target=None);self.kw['evidence']=e
        self.claim();finish.stage_first_applied_change_in_transaction(self.c,
            **(self.finish_kw|{'evidence':e,'resulting_etag':None}))
        self.assertFalse(self.c.booking['active']);self.assertEqual('cancelled',self.c.origin['occupancy_state'])
    def test_own_source_overlap_is_conservatively_rejected(self):
        e=self.kw['evidence'];self.kw['evidence']=replace(e,target=e.source)
        self.denied();self.assertIsNone(self.c.op)
    def test_buffer_touch_is_allowed_one_microsecond_overlap_is_not(self):
        e=self.kw['evidence'];source=e.source
        start=source.ends+timedelta(seconds=source.buffer_after_seconds+e.target.buffer_before_seconds)
        self.kw['evidence']=replace(e,target=replace(e.target,starts=start,ends=start+timedelta(hours=1)))
        self.claim();self.c.op=None;self.c.booking['pending']=None
        self.kw['evidence']=replace(e,target=replace(e.target,starts=start-timedelta(microseconds=1),ends=start+timedelta(hours=1)))
        self.denied()
    def test_another_held_create_blocks_target(self):
        row=deepcopy(self.c.origin)
        import json,hashlib
        cmd=json.loads(row['confirmation_json']);target=self.kw['evidence'].target
        cmd.update(booking_id='other',confirmation_ref='other-confirmation',idempotency_key='other-key',
                   start=m.origin_hook._instant(target.starts),end=m.origin_hook._instant(target.ends))
        row.update(booking_id='other',confirmation_ref='other-confirmation',slot_key='other-key',
                   starts_at=target.starts,ends_at=target.ends,
                   confirmation_json=json.dumps(cmd,sort_keys=True,separators=(',',':'),ensure_ascii=True))
        self.c.extra_creates=[row];self.denied();self.assertIsNone(self.c.op)
    def test_missing_or_corrupt_projection_never_writes(self):
        self.c.origin['buffer_before_seconds']=None;self.denied()
        self.assertFalse(any(s.startswith(('INSERT','UPDATE')) for s,_ in self.c.calls))
    def test_bounded_projection_overflow_rejected(self):
        self.c.extra_creates=[deepcopy(self.c.origin)|{'booking_id':'other'}];self.kw['max_rows']=1
        self.denied();self.assertIsNone(self.c.op)
    def test_default_off_isolation_and_later_revision_rejected(self):
        self.kw['enabled']=False;self.denied();self.assertEqual([],self.c.calls)
        self.kw['enabled']=True;self.c.isolation='serializable';self.denied();self.assertIsNone(self.c.op)
        self.c.isolation='read committed';self.kw['evidence']=replace(self.kw['evidence'],source_booking_revision=1)
        self.denied();self.assertIsNone(self.c.op)
    def test_stale_etag_rejected_before_insert(self):
        self.kw['expected_etag']='"stale"';self.denied();self.assertIsNone(self.c.op)
    def test_insert_failure_does_not_set_pending(self):
        self.c.fail_insert=True;before=self.state();self.denied();self.assertEqual(before,self.state())
    def test_pending_cas_failure_requires_caller_rollback(self):
        self.c.fail='bookings';before=self.state()
        with self.assertRaises(m.ChangeClaimRejected):
            with self.transaction():self.claim()
        self.assertEqual(before,self.state())
    def test_replay_does_not_duplicate_claim_or_clear_pending(self):
        self.claim();before=self.state();self.denied();self.assertEqual(before,self.state())
    def test_lock_before_reads_or_writes_no_transaction_or_provider_management(self):
        self.claim();calls=self.c.calls
        self.assertEqual(m.origin_hook.SHARED_OCCUPANCY_LOCK_SQL,calls[1][0])
        self.assertTrue(all(s.startswith('SELECT') for s,_ in calls[2:6]))
        self.assertFalse(any(s.startswith(('COMMIT','ROLLBACK','SAVEPOINT','DELETE')) for s,_ in calls))

if __name__=='__main__':unittest.main()
