import unittest
from copy import deepcopy
from dataclasses import replace
import test_first_cancel_finalize_v3 as fixture
from nexus_adaptacao import google_create_origin_release as hook
from nexus_adaptacao.calendar_write_candidate import WriteIntent,WriteOutcome
from nexus_adaptacao.pilot_cancel_finalize_v3 import (
    stage_first_cancel_claim_v3_in_transaction,stage_first_cancel_v3_in_transaction,CancelFinalizationRejected)

class Cursor(fixture.Cursor):
    fail_pending=False
    def execute(self,sql,params=()):
        if sql.startswith('SELECT operation_id FROM morpheus_changes_v1.operations'):
            self.calls.append((sql,params));self.result=(params[1],) if self.op else None
        elif sql.startswith('INSERT INTO morpheus_changes_v1.operations'):
            self.calls.append((sql,params));columns=sql.split('(',1)[1].split(')',1)[0].split(',')
            self.op=dict(zip(columns,params));self.result=(self.op['operation_id'],)
        elif sql.startswith('UPDATE morpheus_changes_v1.bookings SET pending='):
            self.calls.append((sql,params))
            pending,clinic,booking,*raw=params
            assert tuple(raw)==tuple(self.booking[k] for k in hook._BOOK_COLUMNS)
            if self.fail_pending:self.result=None;return
            self.booking['pending']=pending;self.result=(pending,)
        else:super().execute(sql,params)

class ClaimTests(unittest.TestCase):
    def setUp(self):
        f=fixture.FinalizerTests();f.setUp();self.addCleanup(f.doCleanups)
        r=f.ref
        self.intent=WriteIntent(r.clinic_id,r.calendar_id,r.professional_id,r.unit_id,r.booking_id,
                               'change-operation','cancel',r.starts_at,r.ends_at,'"etag"')
        self.ref=replace(r,event_id=self.intent.event_id)
        c=f.c;c.origin['event_id']=self.ref.event_id
        c.booking.update(event=self.ref.event_id,pending=None,origin_claim_reference=hook._canonical(self.ref))
        self.c=Cursor(c.origin,{}, {},c.booking)
    def claim(self):
        return stage_first_cancel_claim_v3_in_transaction(self.c,origin=self.ref,intent=self.intent,
            confirmation_reference='change-confirmation',confirmation_digest='a'*64,enabled=True)
    def test_claim_then_finalize_reuses_same_binding_and_preserves_hold_until_final(self):
        self.claim()
        self.assertEqual(self.c.op['state'],'claimed')
        self.assertEqual(self.c.origin['occupancy_state'],'held')
        self.assertTrue(self.c.booking['active'])
        stage_first_cancel_v3_in_transaction(self.c,origin=self.ref,operation_id=self.intent.operation_id,
            intent_fingerprint=self.intent.fingerprint,expected_etag=self.intent.expected_etag,
            confirmation_reference='change-confirmation',confirmation_digest='a'*64,
            outcome=WriteOutcome('applied','delete_acknowledged',self.intent.event_id),enabled=True)
        self.assertEqual(self.c.origin['occupancy_state'],'cancelled')
        self.assertFalse(self.c.booking['active'])
    def test_repeat_or_changed_reservation_is_rejected_without_new_claim(self):
        self.c.booking['etag']='"changed"'
        with self.assertRaises(CancelFinalizationRejected):self.claim()
        self.assertFalse(self.c.op)
        self.c.booking['etag']='"etag"';self.claim()
        before=deepcopy((self.c.op,self.c.booking))
        with self.assertRaises(CancelFinalizationRejected):self.claim()
        self.assertEqual(before,(self.c.op,self.c.booking))
    def test_partial_claim_failure_requires_and_allows_caller_rollback(self):
        before=deepcopy((self.c.op,self.c.booking,self.c.origin))
        self.c.fail_pending=True
        with self.assertRaises(CancelFinalizationRejected):
            try:self.claim()
            except Exception:
                self.c.op,self.c.booking,self.c.origin=deepcopy(before)
                raise
        self.assertEqual(before,(self.c.op,self.c.booking,self.c.origin))
    def test_wrong_event_or_disabled_claim_never_writes(self):
        self.ref=replace(self.ref,event_id='foreign')
        with self.assertRaises(CancelFinalizationRejected):self.claim()
        self.assertEqual(self.c.calls,[])
        with self.assertRaises(CancelFinalizationRejected):
            stage_first_cancel_claim_v3_in_transaction(self.c,origin=self.ref,intent=self.intent,
                confirmation_reference='x',confirmation_digest='a'*64)
        self.assertEqual(self.c.calls,[])
