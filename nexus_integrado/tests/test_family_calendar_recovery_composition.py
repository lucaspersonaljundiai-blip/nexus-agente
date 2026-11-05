"""Actual provider+journal+candidate, injected HTTP and temporary SQLite only."""
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
import copy
import hashlib
import json
import sqlite3
import unittest
from nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate, TestCalendarGrant, WRITE_SCOPE, HttpResponse
from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG
from nexus_adaptacao.rules import Appointment
import test_family_calendar_provider_pg as provider_fixture
from test_family_calendar_write_pg import Database, Crash


class RecoveryCompositionTests(unittest.TestCase):
    def setUp(self):
        self.f=provider_fixture.ProviderTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        f=self.f
        Database(f.path)  # Existing journal fixture schema, in the provider database.
        offer,binding,_=f.prepare_selection()
        raw=json.dumps(offer)
        self.binding=replace(binding,offer_sha256=hashlib.sha256(raw.encode()).hexdigest())
        f.now+=timedelta(seconds=1); f.refresh()
        with f.provider('nexus-piloto',f.contact) as scope,f.connect() as conn,closing(conn.cursor()) as cur:
            scope.begin(cur)
            scope.revalidate_selection(cur,self.binding,offer)
            cur.execute('INSERT INTO nexus_family_pilot_bookings VALUES(%s,%s,%s,%s,%s)',
                        ('nexus-piloto','slot',f.contact,f.source,raw))
            cur.execute('INSERT INTO nexus_family_pilot_events VALUES(%s,%s,%s,%s,%s,%s)',
                        ('nexus-piloto',f.source,f.contact,'',None,'none'))
        self.event=None; self.calls=[]; self.crash=False; self.refresh_in_post=False
        self.grant=TestCalendarGrant('nexus-piloto',f.config.calendar_id,'professional','unit',
            f.now+timedelta(hours=1),'fake-token-never-send-123',(WRITE_SCOPE,),True)
        def factory(binding,guard):
            self.assertEqual(f.active,0)
            return CalendarWriteCandidate(self.grant,transport=self.transport,clock=lambda:f.now,prewrite_check=guard)
        self.adapter=FamilyCalendarWritePG(f.connect,f.provider.write_authority,factory,enabled=True)
        self.assertTrue(self.adapter.prepare(self.binding).persisted)

    def blocker(self,event_id):
        i=self.binding.intent
        digest=hashlib.sha256((i.calendar_id+'|'+event_id+'|'+i.start.isoformat()).encode()).hexdigest()[:28]
        return Appointment('google:'+digest,'bloqueio-google:'+digest,i.professional_id,
                           i.unit_id,i.start,i.end)

    def refresh_busy(self,event_id):
        self.f.now+=timedelta(seconds=121)
        self.f.blockers=(self.blocker(event_id),)
        self.f.refresh()

    def transport(self,request):
        self.assertEqual(self.f.active,0,'HTTP must be outside SQL transaction')
        self.calls.append(request.method)
        if request.method=='GET':
            return HttpResponse(200,copy.deepcopy(self.event)) if self.event else HttpResponse(404)
        self.assertEqual(request.method,'POST')
        self.event=copy.deepcopy(request.body); self.event['etag']='"v1"'
        if self.refresh_in_post: self.refresh_busy(self.binding.intent.event_id)
        if self.crash: raise Crash()
        return HttpResponse(201,copy.deepcopy(self.event))

    def process(self): return self.adapter.process('nexus-piloto',self.binding.intent.operation_id)

    def state(self):
        with closing(sqlite3.connect(self.f.path)) as db:
            return (db.execute('SELECT state FROM nexus_family_calendar_writes').fetchone()[0],
                    db.execute('SELECT delivery_state FROM nexus_family_pilot_events').fetchone()[0])

    def test_post_crash_expired_snapshot_refresh_then_get_only_recovery(self):
        self.crash=True
        with self.assertRaises(Crash): self.process()
        self.assertEqual(self.state(),('attempted','none'))
        self.refresh_busy(self.binding.intent.event_id)
        self.assertEqual(self.f.options(),())  # Own busy event still blocks new offers.
        self.crash=False; self.calls=[]
        result=self.process()
        self.assertEqual(self.calls,['GET'])
        self.assertTrue(result.confirmation_queued)
        self.assertEqual(self.state(),('applied','queued'))
        self.calls=[]; self.process(); self.assertEqual(self.calls,[])

    def test_foreign_blocker_still_prevents_first_create(self):
        self.refresh_busy('unrelated-event')
        result=self.process()
        self.assertEqual(self.calls,[])
        self.assertFalse(result.confirmation_queued)
        self.assertEqual(self.state(),('staged','none'))

    def test_refresh_after_post_before_finalize_does_not_block_own_result(self):
        self.refresh_in_post=True
        result=self.process()
        self.assertEqual(self.calls,['GET','POST'])
        self.assertTrue(result.confirmation_queued)
        self.assertEqual(self.state(),('applied','queued'))

    def test_revoked_authority_blocks_recovery_without_repost(self):
        self.crash=True
        with self.assertRaises(Crash): self.process()
        self.refresh_busy(self.binding.intent.event_id)
        self.f.owner_approved=False; self.calls=[]
        result=self.process()
        self.assertFalse(result.confirmation_queued)
        self.assertEqual(self.calls,[])
        self.assertEqual(self.state(),('attempted','none'))


if __name__=='__main__': unittest.main()
