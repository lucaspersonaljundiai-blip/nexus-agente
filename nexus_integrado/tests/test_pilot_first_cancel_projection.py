"""Essential first-cancel integration checks; scripted DBAPI, not real PG."""
import unittest
import test_pilot_occupancy_projection_v3 as fixture
from nexus_adaptacao import google_create_origin_release as origin
from nexus_adaptacao.pilot_occupancy_evidence_v3 import fingerprint
from nexus_adaptacao.pilot_occupancy_projection_v3 import ProjectionV3Rejected

class FirstCancelTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.Tests();self.f.setUp()
        f=self.f;a=f.a
        op=f.ops[0]
        op.update(operation='cancel',state='applied',starts=a.start,ends=a.end,
                  occupancy_fingerprint=fingerprint('cancel',a,None,'a'*64))
        for key in list(op):
            if key.startswith('target_'):op[key]=None
        f.books[0].update(active=False,pending=None,revision=1)
        receipt=origin.CreateOriginReleaseV1('change',0,1,a.occupancy_digest(),None,
            op['occupancy_fingerprint'],'event',None,'cancelled')
        f.creates[0].update(occupancy_state='cancelled',occupancy_revision=2,
                            occupancy_release_json=origin._canonical(receipt))
        f.events=[dict(operation_id='change',booking='booking',revision=1,event='event',
            resulting_etag=None,source_booking_revision=0,source_occupancy_digest=a.occupancy_digest(),
            result_occupancy_digest=None,occupancy_fingerprint=op['occupancy_fingerprint'])]
    def test_complete_first_cancellation_has_no_remaining_hold(self):
        self.assertEqual(self.f.read(),())
        self.assertEqual(self.f.read(),())
    def test_missing_or_uncertain_proof_does_not_release(self):
        events=self.f.events;self.f.events=[]
        with self.assertRaises(ProjectionV3Rejected):self.f.read()
        self.f.events=events
        self.f.ops[0]['state']='unknown'
        with self.assertRaises(ProjectionV3Rejected):self.f.read()
    def test_divergent_snapshot_and_receipt_fail_closed(self):
        for row,key,value in ((self.f.books[0],'active',True),
                              (self.f.books[0],'revision',True),
                              (self.f.ops[0],'source_occupancy_digest','b'*64),
                              (self.f.events[0],'event','other'),
                              (self.f.creates[0],'occupancy_release_json','{}')):
            previous=row[key];row[key]=value
            with self.subTest(key=key),self.assertRaises(ProjectionV3Rejected):self.f.read()
            row[key]=previous
