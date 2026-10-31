"""Focused cursor-only checks; no live database or Google operations."""
from dataclasses import replace
import unittest
import test_google_create_origin_release as fixture
from nexus_adaptacao import google_create_origin_release as m
from nexus_adaptacao.pilot_occupancy_evidence_v3 import OccupancyV3,fingerprint

class CancelV3Tests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.OriginTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f;r=f.ref
        ev=OccupancyV3(r.clinic_id,r.professional_id,r.calendar_id,r.unit_id,r.service_id,
            r.booking_id,r.buffer_policy_revision,r.starts_at,r.ends_at,r.buffer_before_seconds,r.buffer_after_seconds)
        f.ref=replace(r,occupancy_version=3,buffer_policy_digest=ev.buffer_digest(),occupancy_digest=ev.occupancy_digest())
        fp=fingerprint('cancel',ev,None,'a'*64)
        f.release=m.CreateOriginReleaseV1('change-operation',0,1,ev.occupancy_digest(),None,fp,'event',None,'cancelled')
        c=f.cursor
        c.origin.update(occupancy_version=3,buffer_policy_digest=ev.buffer_digest(),occupancy_digest=ev.occupancy_digest())
        c.op.update(occupancy_version=3,operation='cancel',starts=ev.start,ends=ev.end,
            source_occupancy_digest=ev.occupancy_digest(),source_buffer_policy_digest=ev.buffer_digest(),
            occupancy_fingerprint=fp,target_occupancy_digest=None)
        for k in m._TARGET[2:]:c.op[k]=None
        c.event.update(resulting_etag=None,source_occupancy_digest=ev.occupancy_digest(),
            result_occupancy_digest=None,occupancy_fingerprint=fp)
        c.booking.update(occupancy_version=3,active=False,starts=ev.start,ends=ev.end,
            service_id=ev.service,buffer_before_seconds=ev.before,buffer_after_seconds=ev.after,
            buffer_policy_revision=ev.policy_revision,buffer_policy_digest=ev.buffer_digest(),
            occupancy_digest=ev.occupancy_digest(),origin_claim_reference=m._canonical(f.ref))
    def run_hook(self,enabled=True):
        return m.release_first_cancelled_origin_v3_in_transaction(self.f.cursor,
            origin=self.f.ref,release=self.f.release,enabled=enabled)
    def test_first_cancel_and_replay_preserve_original_audit(self):
        before=dict(self.f.cursor.origin)
        self.assertEqual(self.run_hook(),m.OriginReleaseResult(True,2))
        self.assertEqual(self.f.cursor.origin['occupancy_version'],3)
        for k in before:
            if k not in ('occupancy_state','occupancy_revision','occupancy_release_json'):
                self.assertEqual(before[k],self.f.cursor.origin[k])
        self.f.cursor.booking=None
        self.assertEqual(self.run_hook(),m.OriginReleaseResult(False,2))
    def test_unknown_or_mismatched_fingerprint_never_releases(self):
        for row,key,value in ((self.f.cursor.op,'state','unknown'),
                             (self.f.cursor.op,'confirmation_digest','b'*64),
                             (self.f.cursor.booking,'occupancy_version',2),
                             (self.f.cursor.event,'event','other')):
            old=row[key];row[key]=value
            with self.subTest(key=key),self.assertRaises(m.OriginReleaseRejected):self.run_hook()
            row[key]=old
        self.assertEqual(self.f.cursor.origin['occupancy_state'],'held')
    def test_disabled_and_invalid_digest_rejected_before_sql(self):
        with self.assertRaises(m.OriginReleaseRejected):self.run_hook(False)
        self.f.ref=replace(self.f.ref,occupancy_digest='0'*64)
        with self.assertRaises(m.OriginReleaseRejected):self.run_hook()
        self.assertEqual(self.f.cursor.calls,[])
    def test_cas_failure_propagates_without_own_commit(self):
        self.f.cursor.cas_miss=True
        with self.assertRaises(m.OriginReleaseRejected):self.run_hook()
        self.assertEqual(self.f.cursor.origin['occupancy_state'],'held')
        self.assertFalse(any(sql.startswith(('COMMIT','ROLLBACK','DELETE')) for sql,_ in self.f.cursor.calls))
