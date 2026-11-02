"""Offline existing-ingest wiring, not PG locks, signed-host or provider E2E."""
from dataclasses import replace
import copy
import hashlib
import json
import unittest
from unittest.mock import patch

from nexus_adaptacao import family_pilot_pg as p
from nexus_adaptacao.family_calendar_write_pg import (
    _encode,_decode,_canonical,_episode_template,finalize_episode,CalendarJournalRejected)
from test_family_pilot_calendar_gate import CalendarGateTests,Cursor,Connection
import test_family_pilot_calendar_gate as gate
from test_family_pilot_offer_snapshot import KEY


class EpisodeCursor(Cursor):
    def __init__(self):
        super().__init__();self.episodes=[]
    def execute(self,sql,args=()):
        if sql.startswith(('SELECT episode_id FROM','SELECT booking_id FROM nexus_family_cancel')):
            self.calls.append((sql,args));self.result=[];return
        if sql.startswith('INSERT INTO nexus_family_pilot_bookings') and ',episode_id)' in sql:
            self.episodes.append((args[9],args[7],args[8]))
            # Adapt only the offline legacy fixture parameter layout; production
            # SQL still contains the episode column and exact immutable source.
            return super().execute(sql,args[:9]+args[10:])
        return super().execute(sql,args)


class EpisodeConnection(Connection):
    """Include new fixture ledgers in the same simulated outer transaction."""
    def __enter__(self):
        self.episode_before={name:copy.deepcopy(getattr(self.cur,name))
            for name in ('episodes','history','terminal') if hasattr(self.cur,name)}
        return super().__enter__()
    def __exit__(self,typ,value,tb):
        if typ:
            for name,data in self.episode_before.items():setattr(self.cur,name,data)
        return super().__exit__(typ,value,tb)


class EpisodeRuntimeTests(CalendarGateTests):
    def ingest(self,raw,**kwargs):
        with patch.object(gate,'Connection',EpisodeConnection):
            return super().ingest(raw,**kwargs)

    # Reuse helpers, not inherited legacy test assumptions about v1 IDs.
    def setUp(self):
        super().setUp(); old=self.cur;self.cur=EpisodeCursor()
        self.cur.sessions=copy.deepcopy(old.sessions)
        identity=hashlib.sha256(_canonical([self.clinic,self.contact,
            self.template.mapping_revision,self.template.slot_id]).encode()).hexdigest()
        self.template=replace(self.template,intent=replace(self.template.intent,
            booking_id=identity,operation_id=identity))
        self.episodes_enabled=True;self.admissions=[];self.release_allowed=True
    def check(self,cur,binding):
        self.assertTrue(self.locked)
        return _episode_template(binding)==self.template
    def admit_episode(self,cur,binding):
        self.assertIs(cur,self.cur);self.assertTrue(cur._begun)
        if not self.release_allowed:raise PermissionError('Unresolved predecessor')
        self.admissions.append(binding);return True
    def require_released_predecessors(self,cur):
        if not self.release_allowed:raise PermissionError('Unresolved predecessor')
        return True
    def test_v2_confirmation_uses_existing_journal_and_preserves_proposal(self):
        offer=self.select(); before=self.cur.sessions[self.key]['offer_snapshot']
        raw=self.raw(p._offer_code(offer,self.template.slot_id,'confirm',KEY),'button_reply')
        self.ingest(raw)
        self.assertEqual(len(self.admissions),1)
        b=self.admissions[0]
        self.assertTrue(b.episode_id.startswith('ep2:'))
        self.assertEqual(self.cur.episodes,[(b.episode_id,b.source_event_digest,before)])
        self.assertEqual(_episode_template(b),self.template)
        self.assertEqual(_decode(self.cur.journal[(self.clinic,b.intent.operation_id)][0]),b)
        self.ingest(raw)
        self.assertEqual(len(self.admissions),1) # authenticated-event ingest dedup
        self.assertEqual(len(self.cur.episodes),1)
    def test_unknown_admission_rolls_back_without_journal_or_booking(self):
        offer=self.select();self.release_allowed=False
        with self.assertRaises(PermissionError):
            self.ingest(self.raw(p._offer_code(offer,self.template.slot_id,'confirm',KEY),'button_reply'))
        self.assertFalse(self.cur.bookings);self.assertFalse(self.cur.journal)
        self.assertEqual(self.cur.sessions[self.key]['stage'],'confirm')
    def test_restart_requires_positive_release_before_new_questionnaire(self):
        self.cur.sessions[self.key]['stage']='booked';self.release_allowed=False
        with self.assertRaises(PermissionError):self.ingest(self.raw('REINICIAR'))
        self.assertEqual(self.cur.sessions[self.key]['stage'],'booked')
        self.release_allowed=True;self.ingest(self.raw('REINICIAR'))
        self.assertEqual(self.cur.sessions[self.key]['stage'],'motive')
    def test_v1_bytes_and_deterministic_new_identity(self):
        raw=_encode(self.template)
        self.assertNotIn('episode_id',raw)
        self.assertEqual(_encode(_decode(raw)),raw)
        a=finalize_episode(self.template,event_digest='a'*64,offer_sha256='b'*64)
        self.assertEqual(a,finalize_episode(self.template,event_digest='a'*64,offer_sha256='b'*64))
        b=finalize_episode(self.template,event_digest='c'*64,offer_sha256='b'*64)
        self.assertNotEqual(a.intent.booking_id,b.intent.booking_id)
        self.assertEqual(_encode(_episode_template(a)),raw)
        with self.assertRaises(CalendarJournalRejected):_encode(replace(a,source_event_digest='c'*64))

# Do not silently rerun inherited tests with a deliberately different mode.
for _name in list(vars(CalendarGateTests)):
    if _name.startswith('test_'):
        setattr(EpisodeRuntimeTests,_name,None)

def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(EpisodeRuntimeTests)
