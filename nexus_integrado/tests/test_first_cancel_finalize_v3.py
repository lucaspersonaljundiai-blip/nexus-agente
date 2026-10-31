"""Essential composed finalizer/hook checks, scripted DBAPI only."""
import unittest
from copy import deepcopy
from contextlib import contextmanager
import test_first_cancel_origin_v3 as fixture
import test_google_create_origin_release as old_fixture
from nexus_adaptacao import google_create_origin_release as hook
from nexus_adaptacao.calendar_write_candidate import WriteOutcome
from nexus_adaptacao.pilot_cancel_finalize_v3 import stage_first_cancel_v3_in_transaction,CancelFinalizationRejected

class Cursor(old_fixture.Cursor):
    fail_event=False
    def execute(self,sql,params=()):
        if sql.startswith('UPDATE morpheus_changes_v1.operations'):
            self.calls.append((sql,params))
            state,clinic,opid,*raw=params
            assert tuple(raw)==tuple(self.op[k] for k in (*hook._OP_COLUMNS,'fingerprint'))
            self.op['state']=state;self.result=(state,)
        elif sql.startswith('UPDATE morpheus_changes_v1.bookings'):
            self.calls.append((sql,params))
            active,pending,revision,clinic,bid,*raw=params
            assert tuple(raw)==tuple(self.booking[k] for k in hook._BOOK_COLUMNS)
            self.booking.update(active=active,pending=pending,revision=revision);self.result=(revision,)
        elif sql.startswith('INSERT INTO morpheus_changes_v1.applied_events'):
            self.calls.append((sql,params))
            if self.fail_event:raise OSError('synthetic failure')
            self.event=dict(zip(hook._EVENT_COLUMNS,params[2:]));self.result=(params[3],)
        elif sql.startswith('SELECT '+','.join((*hook._OP_COLUMNS,'fingerprint'))+' FROM'):
            self.calls.append((sql,params));self.result=tuple(self.op[k] for k in (*hook._OP_COLUMNS,'fingerprint'))
        else:super().execute(sql,params)

class FinalizerTests(unittest.TestCase):
    def setUp(self):
        f=fixture.CancelV3Tests();f.setUp();self.addCleanup(f.doCleanups)
        self.ref=f.f.ref;c=f.f.cursor
        c.booking.update(active=True,pending='change-operation',revision=0)
        c.op.update(state='claimed',fingerprint='9'*64)
        self.c=Cursor(c.origin,c.op,{},c.booking)
    def apply(self,outcome=None):
        return stage_first_cancel_v3_in_transaction(self.c,origin=self.ref,operation_id='change-operation',
            intent_fingerprint='9'*64,expected_etag='"etag"',confirmation_reference='change-confirmation',
            confirmation_digest='a'*64,outcome=outcome or WriteOutcome('applied','delete_acknowledged','event'),enabled=True)
    def test_composes_actual_hook_on_same_cursor_without_commit(self):
        result=self.apply()
        self.assertEqual(result.booking_revision,1)
        self.assertFalse(self.c.booking['active'])
        self.assertEqual(self.c.op['state'],'applied')
        self.assertEqual(self.c.origin['occupancy_state'],'cancelled')
        self.assertEqual(self.c.event['resulting_etag'],None)
        self.assertEqual(self.c.calls[1][0],hook.SHARED_OCCUPANCY_LOCK_SQL)
        self.assertFalse(any(s.startswith(('COMMIT','ROLLBACK','DELETE')) for s,_ in self.c.calls))
    def test_failure_propagates_for_full_caller_rollback(self):
        before=deepcopy((self.c.origin,self.c.op,self.c.event,self.c.booking))
        @contextmanager
        def transaction():
            try:yield
            except Exception:
                self.c.origin,self.c.op,self.c.event,self.c.booking=deepcopy(before)
                raise
        self.c.fail_event=True
        with self.assertRaises(CancelFinalizationRejected):
            with transaction():self.apply()
        self.assertEqual(before,(self.c.origin,self.c.op,self.c.event,self.c.booking))
    def test_unknown_provider_result_is_not_finalized(self):
        with self.assertRaises(CancelFinalizationRejected):
            self.apply(WriteOutcome('unknown','cancellation_needs_review','event'))
        self.assertEqual(self.c.calls,[])
    def test_wrong_confirmation_and_replay_do_not_reapply(self):
        self.c.op['confirmation_digest']='b'*64
        with self.assertRaises(CancelFinalizationRejected):self.apply()
        self.assertFalse(any(s.startswith('UPDATE') for s,_ in self.c.calls))
        self.c.op['confirmation_digest']='a'*64
        self.apply();before=deepcopy((self.c.origin,self.c.op,self.c.event,self.c.booking))
        with self.assertRaises(CancelFinalizationRejected):self.apply()
        self.assertEqual(before,(self.c.origin,self.c.op,self.c.event,self.c.booking))
