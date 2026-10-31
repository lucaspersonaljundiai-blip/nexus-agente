"""Offline SQL routing contracts, not proof of PostgreSQL ACL/MVCC semantics."""
import unittest
from unittest.mock import patch
import test_first_cancel_origin_v3 as v3
import test_google_create_origin_release as v2
from nexus_adaptacao import google_create_origin_release as m

class ReceiptTransactionTests(unittest.TestCase):
    def setUp(self):
        self.fx=v3.CancelV3Tests();self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.cursor=self.fx.f.cursor
    def receipt_sql(self):
        return [s for s,_ in self.cursor.calls if 'FROM morpheus_changes_v1.applied_events' in s]
    def test_first_v3_uses_current_transaction_not_update_row_lock(self):
        self.assertTrue(self.fx.run_hook().changed)
        self.assertIn('xmin=pg_current_xact_id()::xid',self.receipt_sql()[0])
        self.assertNotIn('FOR SHARE',self.receipt_sql()[0])
        self.assertIn("pg_current_xact_id() < '4294967296'::xid8",self.receipt_sql()[0])
        self.assertTrue(any('FOR UPDATE' in s and 'trinity_test_booking_claim' in s for s,_ in self.cursor.calls))
        self.assertTrue(any('IS NOT DISTINCT FROM ROW' in s for s,_ in self.cursor.calls))
    def test_old_receipt_filtered_by_database_leaves_origin_held(self):
        execute=self.cursor.execute
        def filtered(sql,args=()):
            execute(sql,args)
            if 'xmin=pg_current_xact_id()::xid' in sql:self.cursor.result=None
        with patch.object(self.cursor,'execute',side_effect=filtered):
            with self.assertRaises(m.OriginReleaseRejected):self.fx.run_hook()
        self.assertEqual(self.cursor.origin['occupancy_state'],'held')
        self.assertFalse(any(s.startswith('UPDATE') for s,_ in self.cursor.calls))
    def test_v3_replay_retains_share_lock_and_no_change(self):
        self.fx.run_hook();self.cursor.calls.clear();self.cursor.booking=None
        self.assertFalse(self.fx.run_hook().changed)
        self.assertTrue(self.receipt_sql()[0].endswith('FOR SHARE'))
        self.assertFalse(any(s.startswith('UPDATE') for s,_ in self.cursor.calls))
    def test_v2_first_and_replay_keep_original_lock(self):
        fx=v2.OriginTests();fx.setUp();self.addCleanup(fx.doCleanups)
        self.assertTrue(fx.run_hook().changed);self.assertFalse(fx.run_hook().changed)
        queries=[s for s,_ in fx.cursor.calls if 'FROM morpheus_changes_v1.applied_events' in s]
        self.assertEqual(len(queries),2)
        self.assertTrue(all(s.endswith('FOR SHARE') and 'xmin' not in s for s in queries))

    def test_epoch_bound_is_fail_closed_not_a_wraparound_bypass(self):
        execute=self.cursor.execute
        def epoch_not_supported(sql,args=()):
            execute(sql,args)
            if "pg_current_xact_id() < '4294967296'::xid8" in sql:
                self.cursor.result=None
        with patch.object(self.cursor,'execute',side_effect=epoch_not_supported):
            with self.assertRaises(m.OriginReleaseRejected):self.fx.run_hook()
        self.assertEqual(self.cursor.origin['occupancy_state'],'held')
        self.assertFalse(any(s.startswith('UPDATE') for s,_ in self.cursor.calls))

    def test_unsupported_epoch_rejected_before_claim_or_provider(self):
        import test_first_cancel_claim_v3 as claim_fixture
        from nexus_adaptacao.pilot_cancel_finalize_v3 import CancelFinalizationRejected
        fx=claim_fixture.ClaimTests();fx.setUp();self.addCleanup(fx.doCleanups)
        execute=fx.c.execute
        def unsupported(sql,args=()):
            execute(sql,args)
            if 'FROM trinity_test_booking_claim' in sql:
                self.assertIn("pg_current_xact_id() < '4294967296'::xid8",sql)
                fx.c.result=None
        with patch.object(fx.c,'execute',side_effect=unsupported):
            with self.assertRaises(CancelFinalizationRejected):fx.claim()
        self.assertFalse(fx.c.op)
        self.assertFalse(any(s.startswith(('INSERT','UPDATE')) for s,_ in fx.c.calls))
