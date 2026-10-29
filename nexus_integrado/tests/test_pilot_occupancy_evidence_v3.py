"""Synthetic deterministic v3 vectors; no database or authorizations."""
import unittest
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from nexus_adaptacao.pilot_occupancy_evidence_v3 import OccupancyV3, overlaps, fingerprint, snapshot_digest

class Tests(unittest.TestCase):
    def setUp(self):
        s=datetime(2026,1,1,12,tzinfo=timezone.utc)
        self.a=OccupancyV3('clinic','prof','calendar','unit','service','booking','rev',s,s+timedelta(minutes=30),300,600)
    def test_golden_vectors_and_timezone(self):
        a=self.a
        self.assertEqual(a.buffer_digest(),'848d7a549edba07b744909ef5177f1d27855ccd699319dd831f881ff8358c715')
        self.assertEqual(a.occupancy_digest(),'f96a9a27667dfda72f808acdebcbad482d0f13b62aa22cd4f0c709830aae3292')
        self.assertEqual(fingerprint('cancel',a,None,'a'*64),'adcd769c25e0882a48f33136883975e06a6abf7b856bccac78fcc26b8b3f3041')
        self.assertEqual(snapshot_digest([a]),'4a32a23f070a32a24c692fe6a8a1a314e8d62a25f577c35ecb8474a12b5c943e')
        zone=timezone(timedelta(hours=-3))
        self.assertEqual(a,replace(a,start=a.start.astimezone(zone),end=a.end.astimezone(zone)))
    def test_overlap_and_adjacent_across_lanes_and_identity(self):
        a=self.a;b=replace(a,booking='other',calendar='other-calendar',unit='other-unit',start=a.end+timedelta(minutes=10),end=a.end+timedelta(minutes=40),before=0,after=0)
        self.assertFalse(overlaps(a,b));self.assertTrue(overlaps(a,replace(b,start=b.start-timedelta(seconds=1))))
        self.assertFalse(overlaps(a,replace(b,professional='other')))
    def test_order_repetition_changes_and_unknown_pair(self):
        a=self.a;b=replace(a,start=a.end+timedelta(hours=1),end=a.end+timedelta(hours=1,minutes=30))
        self.assertEqual(snapshot_digest([a,b]),snapshot_digest([b,a]))
        self.assertNotEqual(snapshot_digest([a,b]),snapshot_digest([a]))
        self.assertNotEqual(a.occupancy_digest(),replace(a,unit='other').occupancy_digest())
        with self.assertRaises(ValueError):snapshot_digest([a,a])
    def test_unknown_version_and_invalid_ranges_rejected(self):
        for changes in ({'version':2},{'version':True},{'start':self.a.start.replace(tzinfo=None)},
                        {'end':self.a.start},{'before':-1},{'after':86401}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):replace(self.a,**changes)
        with self.assertRaises(ValueError):snapshot_digest([self.a,object()])
    def test_fingerprint_cannot_mix_booking_or_fake_cancel_target(self):
        a=self.a
        with self.assertRaises(ValueError):fingerprint('reschedule',a,replace(a,booking='foreign'),'a'*64)
        with self.assertRaises(ValueError):fingerprint('cancel',a,a,'a'*64)
        self.assertNotEqual(fingerprint('reschedule',a,replace(a,unit='other'),'a'*64),fingerprint('cancel',a,None,'a'*64))

if __name__=='__main__':unittest.main()
